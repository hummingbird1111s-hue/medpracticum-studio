"""The student's own college logo, kept in the database.

Uploaded files are lost on redeploy and are not served in production, so the
image is stored as a data URI in a UserFormat row (kind='logo').
"""
import base64
import io

from .models import UserFormat

MAX_BYTES = 4 * 1024 * 1024


def logo_uri(user):
    row = UserFormat.objects.filter(user=user, kind='logo').first()
    return (row.sections or {}).get('uri', '') if row else ''


def open_logo(uri):
    from PIL import Image
    image = Image.open(io.BytesIO(base64.b64decode(uri.split(',', 1)[1])))
    image.load()
    return image


def save_logo(user, upload):
    """Raises ValueError with a message for the student."""
    from PIL import Image
    if upload.size > MAX_BYTES:
        raise ValueError('That image is over 4 MB. Upload a smaller one.')
    try:
        image = Image.open(upload)
        image.load()
    except Exception:
        raise ValueError('That file is not a readable PNG or JPG image.')
    image.thumbnail((600, 600))
    if image.mode != 'RGBA':
        image = image.convert('RGBA')
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    uri = 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')
    UserFormat.objects.update_or_create(user=user, kind='logo', defaults={'sections': {'uri': uri}})


def remove_logo(user):
    UserFormat.objects.filter(user=user, kind='logo').delete()
