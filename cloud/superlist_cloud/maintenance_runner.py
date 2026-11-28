"""容器后台维护入口，每半分钟清理一次，失败只写错误类型并重试。"""

import logging
import signal
import threading
from .config import Settings
from .db import make_engine, session_factory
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
    try:
        while not stop.is_set():
            try:
                result = maintain(sessions)
                log.info("维护完成 %s", result)
            except Exception as error:
                log.error("维护未完成，下次继续重试 type=%s", type(error).__name__)
            stop.wait(30)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
