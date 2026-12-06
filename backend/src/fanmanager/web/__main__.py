"""Entry point: python -m fanmanager.web"""
import uvicorn
from fanmanager.web.app import create_app
from fanmanager.web.config import Settings

settings = Settings()
app = create_app(settings)

if __name__ == "__main__":
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )