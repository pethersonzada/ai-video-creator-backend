"""Provider contract. No hosted inference adapter is activated in this release."""
from typing import Protocol, Callable
import json

class InvalidStoryboard(ValueError):
    pass

def validate_storyboard(board):
    if not isinstance(board, dict):
        raise InvalidStoryboard("Storyboard deve ser um objeto.")
    scenes = board.get("scenes")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 60:
        raise InvalidStoryboard("O storyboard deve conter de 1 a 60 cenas.")
    for scene in scenes:
        if not isinstance(scene, dict):
            raise InvalidStoryboard("Cena inválida.")
        lines = scene.get("lines")
        if lines is None:
            lines = [scene.get("narration")]
        if not isinstance(lines, list) or not 1 <= len(lines) <= 5 or any(
            not isinstance(line, str) or not line.strip() or len(line) > 500 for line in lines
        ):
            raise InvalidStoryboard("Cada cena precisa de 1 a 5 falas válidas.")
        blocking = scene.get("blocking")
        if blocking is not None and (
            not isinstance(blocking, list) or len(blocking) != len(lines) or
            any(not isinstance(beat, dict) or not isinstance(beat.get("id"), str) for beat in blocking)
        ):
            raise InvalidStoryboard("Cada fala dirigida exige um acontecimento.")
    duration = board.get("duration")
    if duration is not None and (type(duration) is not int or not 10 <= duration <= 90):
        raise InvalidStoryboard("Duração inválida.")
    try:
        if len(json.dumps(board, ensure_ascii=False, allow_nan=False).encode()) > 480 * 1024:
            raise InvalidStoryboard("Storyboard excede o limite.")
    except (TypeError, OverflowError, RecursionError, ValueError) as exc:
        raise InvalidStoryboard("Dados de storyboard inválidos.") from exc
    return board

class Cancelled(Exception):
    pass

class Provider(Protocol):
    id: str
    def generate(self, request: dict, cancelled: Callable[[], bool]) -> dict: ...

class AssistedProvider:
    """Validates an externally authored storyboard; does not generate text."""
    id = "assisted"
    def generate(self, request, cancelled):
        if cancelled():
            raise Cancelled()
        result = validate_storyboard(request["storyboard"])
        if cancelled():
            raise Cancelled()
        return result

ACTIVE = {"assisted": AssistedProvider()}
def catalog():
    return [
        {"id": "assisted", "enabled": True, "kind": "validation", "models": []},
        {"id": "procedural", "enabled": True, "kind": "browser", "models": []},
        {"id": "chatgpt", "enabled": False, "reason": "official_authorization_pending", "models": []},
        {"id": "groq", "enabled": False, "reason": "free_account_not_verified", "models": []},
        {"id": "openrouter", "enabled": False, "reason": "free_model_license_and_account_not_verified", "models": []},
    ]
