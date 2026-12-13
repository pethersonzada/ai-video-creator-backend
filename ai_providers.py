"""Zero-budget adapters and deterministic storyboard validation."""
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASES = {
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "cerebras": "https://api.cerebras.ai/v1",
}
WORLDS = ("ocean", "space", "forest", "desert", "city", "lab")
ACTIONS = ("arrive", "search", "reach", "reveal", "leave")
CONTRACT = ('{"title":"texto","kind":"fiction","world":"city","duration":65,'
            '"scenes":[{"action":"arrive","label":"texto","lines":["narração em português"]}]}')
RULES = (
    'Retorne somente JSON conforme este formato: ' + CONTRACT +
    '. Use 2 a 5 cenas, identificadores de ação distintos entre ' + ', '.join(ACTIONS) +
    '. Mundos permitidos: ' + ', '.join(WORLDS) +
    '. Cada cena tem 1 a 5 falas de até 180 caracteres e rótulo de até 45. '
    'Use premissa original, gancho rápido, conflito crescente e desfecho coerente. '
    'A narração deve descrever acontecimentos que a ação do plano possa mostrar.'
)

class ProviderError(Exception):
    def __init__(self, code=0, delay=0):
        self.code = code
        self.delay = delay

def configured():
    for name in BASES:
        prefix = name.upper()
        if name == "cerebras" and os.getenv("CEREBRAS_TRIAL_AUTHORIZED") != "1":
            continue
        if name == "groq" and os.getenv("GROQ_FREE_ACCOUNT_CONFIRMED") != "1":
            continue
        key = os.getenv(prefix + "_API_KEY")
        for model in os.getenv(prefix + "_REVIEWED_MODELS", "").split():
            if key and (name != "openrouter" or model.endswith(":free")):
                yield name, model, key

def unique_pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value

def valid_text(value, length):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= length

def parse_board(content):
    board = json.loads(content, object_pairs_hook=unique_pairs)
    if not isinstance(board, dict) or set(board) != {"title", "kind", "world", "scenes", "duration"}:
        raise ValueError("board fields")
    scenes = board["scenes"]
    if (not valid_text(board["title"], 100) or board["kind"] != "fiction" or board["world"] not in WORLDS
            or type(board["duration"]) is not int or not 15 <= board["duration"] <= 90
            or not isinstance(scenes, list) or not 2 <= len(scenes) <= 5):
        raise ValueError("board values")
    seen = set()
    for scene in scenes:
        if not isinstance(scene, dict) or set(scene) != {"action", "label", "lines"}:
            raise ValueError("scene fields")
        action, label, lines = scene["action"], scene["label"], scene["lines"]
        if (action not in ACTIONS or action in seen or not valid_text(label, 45)
                or not isinstance(lines, list) or not 1 <= len(lines) <= 5
                or any(not valid_text(line, 180) or any(len(word) > 34 for word in line.split()) for line in lines)):
            raise ValueError("scene values")
        seen.add(action)
    return board

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def complete(name, model, key, instruction, context):
    options = {}
    if name == "openrouter":
        if not model.endswith(":free"):
            raise ProviderError(403)
        options["provider"] = {"allow_fallbacks": False, "require_parameters": True,
                               "max_price": {"prompt": 0, "completion": 0}}
    payload = {"model": model, "response_format": {"type": "json_object"},
               "messages": [{"role": "system", "content": RULES + " " + instruction},
                            {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
               **options}
    request = Request(BASES[name] + "/chat/completions", data=json.dumps(payload).encode(),
                      headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=25) as response:
            body = json.loads(response.read(256 * 1024))
        usage = body.get("usage") or {}
        tokens = usage.get("total_tokens", 0)
        return body["choices"][0]["message"]["content"], tokens if type(tokens) is int and tokens >= 0 else 0
    except HTTPError as error:
        retry = error.headers.get("Retry-After", "")
        raise ProviderError(error.code, min(3600, int(retry)) if re.fullmatch(r"[0-9]{1,6}", retry) else 0) from None
    except (URLError, OSError, ValueError, KeyError, IndexError, TypeError):
        raise ProviderError() from None
