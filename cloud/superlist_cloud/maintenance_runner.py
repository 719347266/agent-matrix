"""容器后台维护入口，每十分钟清理一次，失败只写错误类型并重试。"""

import logging
import signal
import threading
from .config import Settings
from .db import make_engine, session_factory
from .quota import load_plans
from .storage import LocalStorage, S3Storage
from .maintenance import maintain


def main():
    logging.basicConfig(level=logging.INFO)
    log = logging.getLogger("superlist.maintenance")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    settings = Settings()
    engine = make_engine(settings.database_url)
    sessions = session_factory(engine)
    storage = (
        S3Storage(settings)
        if settings.storage_backend == "s3"
        else LocalStorage(settings.storage_path)
    )
    try:
        while not stop.is_set():
            try:
                result = maintain(sessions, storage, load_plans(settings.plans_file))
                log.info("维护完成 %s", result)
            except Exception as error:
                log.error("维护未完成，下次继续重试 type=%s", type(error).__name__)
            stop.wait(600)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
