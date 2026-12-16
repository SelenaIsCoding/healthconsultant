import time
from dotenv import load_dotenv
from sqlalchemy.orm import sessionmaker
from backend.attachments.lifecycle import drain_cleanup
from backend.knowledge.service import ingest_enabled
from backend.knowledge.jobs import run_once
from backend.migrations.runner import configured_engine, require_current
from backend.rag.model import SiliconFlowEmbeddings


def main():
    load_dotenv()
    engine = configured_engine()
    require_current(engine)
    factory = sessionmaker(bind=engine)
    provider = SiliconFlowEmbeddings() if ingest_enabled() else None
    while True:
        drain_cleanup()
        if provider is None or not run_once(factory, provider):
            time.sleep(2)


if __name__ == "__main__":
    main()
