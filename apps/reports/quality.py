"""Replace a broken introduction with a plain, factual one."""
import logging

logger = logging.getLogger(__name__)


def _is_fragment(text):
    text = (text or '').strip()
    return (len(text.split()) < 30 or not text[0].isupper()
            or text.count('(') != text.count(')'))


def sound_introduction(session, text):
    if not _is_fragment(text):
        return text
    logger.warning('Introduction for attachment %s was a fragment; replaced', session.pk)
    try:
        from .local_drafter import (_facility_info, _fmt_date, _school_name, _units, _user_info)
        user, place = _user_info(session), _facility_info(session)
        units = [name for name, _days in _units(session)]
        if len(units) > 1:
            units = [', '.join(units[:-1]) + ' and ' + units[-1]]
        where = f" in {place['location']}" if place['location'] else ''
        worked = f" During this period I worked in {units[0]}." if units else ''
        return (
            f"I am {user['name']}, a Level {user['level']} {user['dept']} student at "
            f"{_school_name(session)}. I undertook my practicum attachment at {place['name']}{where} "
            f"from {_fmt_date(session.start_date)} to {_fmt_date(session.end_date)}.{worked} "
            f"This report describes the activities I performed, the skills I acquired, the challenges "
            f"I faced and the lessons I learnt during the attachment."
        )
    except Exception:
        logger.exception('Could not rewrite the introduction')
        return text
