# apps/reports/ai_search.py
"""
Web-grounded AI calls.

The normal _call_ai() is a plain chat completion: the model only knows what it
memorised, so small facilities (e.g. "Diaso Health Centre") come back empty.
This module calls each provider WITH its built-in web-search tool:

  * Gemini    -> google_search grounding
  * Anthropic -> web_search server tool
  * OpenAI    -> Responses API web_search_preview

Returns (text, n_sources). n_sources == 0 means the model answered without
actually finding web pages, so callers must treat the answer as low confidence.

Settings / env (all optional):
  REPORT_AI_SEARCH_PROVIDER        gemini | anthropic | openai  (default: first with a key)
  REPORT_AI_SEARCH_MODEL_GEMINI    default gemini-2.5-flash
  REPORT_AI_SEARCH_MODEL_ANTHROPIC default claude-sonnet-4-6
  REPORT_AI_SEARCH_MODEL_OPENAI    default gpt-4o-mini
  REPORT_AI_SEARCH_TIMEOUT         seconds, default 90
  REPORT_AI_SEARCH_CALLABLE        dotted path fn(prompt, max_tokens) -> (text, n_sources)
"""

import logging

from . import ai_drafting

logger = logging.getLogger(__name__)


def _setting(name, default=None):
    return ai_drafting._ai_setting(name, default)


def _gemini(prompt, max_tokens, temperature, timeout):
    key = _setting('GEMINI_API_KEY') or _setting('GOOGLE_API_KEY')
    if not key:
        return None
    model = _setting('REPORT_AI_SEARCH_MODEL_GEMINI', 'gemini-2.5-flash')
    data = ai_drafting._http_json(
        f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}',
        {'Content-Type': 'application/json'},
        {
            'contents': [{'parts': [{'text': prompt}]}],
            'tools': [{'google_search': {}}],
            'generationConfig': {'temperature': temperature, 'maxOutputTokens': max_tokens},
        },
        timeout,
    )
    if not data:
        return None
    try:
        cand = data['candidates'][0]
        text = ''.join(p.get('text', '') for p in cand['content']['parts']).strip()
        sources = len((cand.get('groundingMetadata') or {}).get('groundingChunks') or [])
    except Exception:
        logger.exception('Gemini grounded reply could not be parsed')
        return None
    return (text, sources) if text else None


def _anthropic(prompt, max_tokens, temperature, timeout):
    key = _setting('ANTHROPIC_API_KEY')
    if not key:
        return None
    model = _setting('REPORT_AI_SEARCH_MODEL_ANTHROPIC', 'claude-sonnet-4-6')
    data = ai_drafting._http_json(
        'https://api.anthropic.com/v1/messages',
        {'x-api-key': key, 'anthropic-version': '2023-06-01',
         'content-type': 'application/json'},
        {
            'model': model,
            'max_tokens': max_tokens,
            'temperature': temperature,
            'tools': [{'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': 5}],
            'messages': [{'role': 'user', 'content': prompt}],
        },
        timeout,
    )
    if not data:
        return None
    blocks = data.get('content', [])
    text = ''.join(b.get('text', '') for b in blocks if b.get('type') == 'text').strip()
    sources = sum(1 for b in blocks if b.get('type') == 'web_search_tool_result')
    return (text, sources) if text else None


def _openai(prompt, max_tokens, temperature, timeout):
    key = _setting('OPENAI_API_KEY')
    if not key:
        return None
    model = _setting('REPORT_AI_SEARCH_MODEL_OPENAI', 'gpt-4o-mini')
    data = ai_drafting._http_json(
        'https://api.openai.com/v1/responses',
        {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
        {
            'model': model,
            'input': prompt,
            'tools': [{'type': 'web_search_preview'}],
            'max_output_tokens': max_tokens,
        },
        timeout,
    )
    if not data:
        return None
    text_parts, sources = [], 0
    for item in data.get('output', []):
        if item.get('type') == 'web_search_call':
            sources += 1
        if item.get('type') == 'message':
            for c in item.get('content', []):
                if c.get('type') == 'output_text':
                    text_parts.append(c.get('text', ''))
                    sources += len(c.get('annotations') or [])
    text = ''.join(text_parts).strip()
    return (text, sources) if text else None


_PROVIDERS = {'gemini': _gemini, 'anthropic': _anthropic, 'openai': _openai}


def search_research(prompt, max_tokens=2000, temperature=0.2):
    """Run a web-grounded prompt. Returns (text, n_sources) or (None, 0)."""
    dotted = _setting('REPORT_AI_SEARCH_CALLABLE')
    if dotted:
        try:
            from django.utils.module_loading import import_string
            result = import_string(dotted)(prompt, max_tokens=max_tokens)
            if result:
                return result
        except Exception:
            logger.exception('REPORT_AI_SEARCH_CALLABLE %s failed', dotted)

    timeout = float(_setting('REPORT_AI_SEARCH_TIMEOUT', 90))
    preferred = str(_setting('REPORT_AI_SEARCH_PROVIDER') or '').lower().strip()
    order = ([preferred] if preferred in _PROVIDERS else []) + \
            [p for p in ('gemini', 'anthropic', 'openai') if p != preferred]

    best = None
    for name in order:
        try:
            result = _PROVIDERS[name](prompt, max_tokens, temperature, timeout)
        except Exception:
            logger.exception('Grounded search via %s raised', name)
            continue
        if not result:
            continue
        if result[1] > 0:
            return result            # real web sources found
        best = best or result        # keep an ungrounded answer as last resort
    return best if best else (None, 0)