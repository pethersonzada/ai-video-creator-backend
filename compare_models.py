"""Print comparable results from configured, reviewed free model IDs."""
import json
from ai_providers import ProviderError, complete, configured, parse_board

THEMES = (
    "Um homem recebe uma ligação de si mesmo, enviada do futuro.",
    "A última guardiã de um aqueduto fictício descobre que a cidade desvia a água.",
    "Uma astronauta entra em uma estação que reage à sua presença.",
)

if __name__ == "__main__":
    models = list(configured())
    if not models:
        raise SystemExit("Nenhum modelo gratuito revisado foi configurado.")
    for provider, model, key in models:
        for theme in THEMES:
            row = {"provider": provider, "model": model, "theme": theme, "valid": False}
            try:
                content, tokens = complete(provider, model, key, "Crie um storyboard de 65 segundos.", {"theme": theme})
                row.update(tokens=tokens, storyboard=parse_board(content), valid=True)
            except (ValueError, TypeError, RecursionError, ProviderError) as error:
                row["error"] = getattr(error, "code", "invalid_storyboard")
            print(json.dumps(row, ensure_ascii=False))
