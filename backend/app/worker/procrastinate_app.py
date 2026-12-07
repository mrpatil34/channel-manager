from procrastinate import App, PsycopgConnector

from app.config import get_settings

app = App(
    connector=PsycopgConnector(conninfo=get_settings().procrastinate_conninfo),
    import_paths=["app.worker.tasks"],
)
