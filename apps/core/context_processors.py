import re
from pathlib import Path

from django.conf import settings


def ui_settings(request):
    """Expose the service-worker VERSION to every template."""
    version = 'unknown'
    try:
        sw = Path(settings.BASE_DIR) / 'static' / 'service-worker.js'
        text = sw.read_text(encoding='utf-8')
        m = re.search(r"const\s+VERSION\s*=\s*['\"]([^'\"]+)['\"]", text)
        if m:
            version = m.group(1)
    except Exception:
        pass
    return {'app_version': version}
