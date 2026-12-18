import nest_asyncio; nest_asyncio.apply()
import logging
import logging.config
import os
import sys
import time
import schedule
import json
import random
import signal as os_signal
import threading
from runtime_support import RecoveryWorker, RedactingFormatter
from entity_lifecycle import EntityLifecycle
from error_watcher import ErrorWatcher
from sensor_updator import SensorUpdator
from ha_connection import HAConnectionMonitor, RecoverySignal
from recovery_controller import RecoveryController

from datetime import datetime,timedelta
from const import *
from data_fetcher import DataFetcher

def main():
    global RETRY_TIMES_LIMIT
    if 'PYTHON_IN_DOCKER' not in os.environ:
        # 读取 .env 文件
        import dotenv
        dotenv.load_dotenv(verbose=True)
    collection_enabled = True
    addon_options = None
    if os.getenv("LUXE_REQUIRE_MIGRATION") == "1" and not os.path.isfile("/data/options.json"):
        logging.error("缺少迁移配置；禁止采集和实体发布")
        sys.exit(1)
    if os.path.isfile('/data/options.json'):
        try:
            with open('/data/options.json') as f:
                options = json.load(f)
            if not isinstance(options, dict):
                raise ValueError("invalid options")
            addon_options = options
            for key, value in options.items():
                os.environ[key] = str(value)
            import const
            const.LLM_API_KEY = os.getenv('LLM_API_KEY', '').strip()
            const.LLM_BASE_URL = os.getenv('LLM_BASE_URL', 'https://api.siliconflow.cn/v1')
            const.LLM_MODEL = os.getenv('LLM_MODEL', 'Qwen/Qwen3.5-35B-A3B')
            logging.info(f"当前以Homeassistant Add-on 形式运行.")
        except Exception as e:
            logging.error("读取 options.json 文件失败（%s），程序退出", type(e).__name__)
            sys.exit(1)

    try:
        PHONE_NUMBER = os.getenv("PHONE_NUMBER")
        PASSWORD = os.getenv("PASSWORD")
        HASS_URL = os.getenv("HASS_URL")
        JOB_START_TIME = os.getenv("JOB_START_TIME","07:00" ).strip('"').strip("'")
        LOG_LEVEL = os.getenv("LOG_LEVEL","INFO")
        VERSION = os.getenv("VERSION")
        RETRY_TIMES_LIMIT = int(os.getenv("RETRY_TIMES_LIMIT", 5))

        logger_init(LOG_LEVEL)
        logging.info(f"当前以Docker镜像方式运行。")
    except Exception as e:
        logging.error(f"读取 .env 文件失败，程序将退出，错误信息: {e}。")
        sys.exit()

    if addon_options is not None:
        from pathlib import Path
        from migration_gate import check_startup
        from tools.luxe_migration import MigrationError
        try:
            collection_enabled = check_startup(Path("/data"), Path("/config/sgcc/sgcc_usage.db"),
                                               input_bundle=Path("/migration_input/migration"))
        except MigrationError as exc:
            # MigrationError messages are fixed diagnostics (or schema option names),
            # never raw option values, cache rows, paths or credentials.
            logging.error("迁移启动检查未通过（MigrationError: %s）；禁止采集和实体发布", str(exc))
            sys.exit(1)
        except Exception as exc:
            logging.error("迁移启动检查未通过（%s）；禁止采集和实体发布", type(exc).__name__)
            sys.exit(1)
        logging.info("迁移启动检查通过；国网采集%s", "已启用" if collection_enabled else "暂禁用")
    logging.info(f"当前仓库版本为 {VERSION}，仓库地址为 https://github.com/Boxzhi/sgcc_electricity_new.git")
    current_datetime = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logging.info(f"当前日期为 {current_datetime}。")

    logging.info(f"开始初始化 ErrorWatcher")
    ErrorWatcher.init(root_dir='/data/errors')
    logging.info(f'ErrorWatcher 初始化完成！')
    shutdown = threading.Event()
    recovery_signal = RecoverySignal()
    fetcher = (DataFetcher(PHONE_NUMBER, PASSWORD, on_cached=recovery_signal.request,
                           should_stop=shutdown.is_set) if collection_enabled else None)
    updator = SensorUpdator(should_stop=shutdown.is_set)

    # 生成随机延迟时间（-10分钟到+10分钟）
    random_delay_minutes = random.randint(-10, 10)
    parsed_time = datetime.strptime(JOB_START_TIME, "%H:%M") + timedelta(minutes=random_delay_minutes)
    logging.info("国网定时采集已配置")

    # 添加随机延迟
    next_run_time = parsed_time + timedelta(hours=12)

    if collection_enabled:
        logging.info(f'下次运行时间为每天 {parsed_time.strftime("%H:%M")} 和 {next_run_time.strftime("%H:%M")}')
        schedule.every().day.at(parsed_time.strftime("%H:%M")).do(run_task, fetcher, shutdown)
        schedule.every().day.at(next_run_time.strftime("%H:%M")).do(run_task, fetcher, shutdown)
    else:
        logging.info("迁移验证模式：仅恢复本地实体，禁止国网采集")

    # 重发缓存到 HA 的间隔（分钟），默认 60 分钟，用于防止 HA 重启后数据丢失
    CACHE_REPUBLISH_INTERVAL = int(os.getenv("CACHE_REPUBLISH_INTERVAL", "60"))
    # Integrity checks supersede the hourly replay; preserve the configured interval as an upper bound.
    recovery = RecoveryController(lambda: restore_cached_states(updator),
                                  interval=min(60, max(1, CACHE_REPUBLISH_INTERVAL) * 60))

    # Keep the synchronous browser/SQLite collector on its original thread.
    # Only the recovery worker publishes HA states in the production runtime.
    monitor = HAConnectionMonitor(HASS_URL, os.getenv("HASS_TOKEN"), recovery_signal)
    worker = RecoveryWorker(recovery, recovery_signal, shutdown=shutdown)
    lifecycle = EntityLifecycle(updator, recovery_signal, shutdown, worker)

    def request_shutdown(signum, frame):
        shutdown.set()

    previous = {sig: os_signal.signal(sig, request_shutdown)
                for sig in (os_signal.SIGTERM, os_signal.SIGINT)}
    try:
        worker.start()
        lifecycle.start()
        monitor.start()
        while not shutdown.is_set():
            schedule.run_pending()
            shutdown.wait(1)
    finally:
        shutdown.set()
        monitor.stop()
        # The independent lifecycle thread stops advertising availability and
        # waits for the recovery publisher to finish before invalidating states.
        if not lifecycle.stop():
            logging.warning("国网实体停止清理未完成；由 HA 侧超时守护兜底")
        if not worker.stop(timeout=0):
            logging.warning("国网恢复线程尚未退出；进程退出时结束")
        for sig, handler in previous.items():
            os_signal.signal(sig, handler)


def restore_cached_states(updator: SensorUpdator):
    try:
        return updator.republish()
    except Exception:
        logging.warning("本地缓存恢复异常；不会触发国网登录。")
        return False


def run_task(data_fetcher: DataFetcher, shutdown=None):
    if shutdown is not None and shutdown.is_set():
        return
    data_fetcher.begin_collection()
    for retry_times in range(1, RETRY_TIMES_LIMIT + 1):
        if shutdown is not None and shutdown.is_set():
            return
        try:
            data_fetcher.fetch()
            return
        except RuntimeError as e:
            # LLM 配置错误等不可恢复错误，立即退出
            logging.error("采集任务致命错误（%s），程序退出", type(e).__name__)
            sys.exit(1)
        except Exception as e:
            logging.error("采集任务失败（%s），剩余 %d 次重试", type(e).__name__, RETRY_TIMES_LIMIT - retry_times)
            continue

def logger_init(level: str):
    logger = logging.getLogger()
    logger.setLevel(level.strip().strip('\'" '))  # 兼容 .env 中带引号和空格的 LOG_LEVEL
    # 清除已有 handler（避免 basicConfig 自动添加的默认 handler 导致日志重复）
    logger.handlers.clear()
    logging.getLogger("urllib3").setLevel(logging.CRITICAL)
    format = RedactingFormatter("%(asctime)s  [%(levelname)-8s] ---- %(message)s", "%Y-%m-%d %H:%M:%S")
    sh = logging.StreamHandler(stream=sys.stdout)
    sh.setFormatter(format)
    logger.addHandler(sh)


if __name__ == "__main__":
    main()
