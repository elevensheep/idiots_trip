"""패키지의 YAML 프롬프트를 모델 호출 메시지로 구성한다."""

import json
from functools import cache
from importlib.resources import files

import yaml

from trip_app.core.client import LLMMessage
from trip_app.core.exceptions import PromptConfigurationError


@cache
def information_prompt() -> str:
    try:
        source = files(__package__).joinpath("information.yml").read_text(encoding="utf-8")
        document = yaml.safe_load(source)
    except (OSError, UnicodeError, yaml.YAMLError):
        raise PromptConfigurationError("정보 수집 프롬프트를 불러오지 못했습니다.") from None
    if not isinstance(document, dict) or set(document) != {"system"}:
        raise PromptConfigurationError("정보 수집 프롬프트의 YAML 형식을 확인하세요.")
    prompt = document["system"]
    if not isinstance(prompt, str) or not prompt.strip():
        raise PromptConfigurationError("정보 수집 시스템 프롬프트가 필요합니다.")
    return prompt


def recommendation_messages(
    prompt: str, purpose: str, custom_purpose: str | None, constraints: str | None
) -> tuple[LLMMessage, ...]:
    context = json.dumps(
        {"purpose": purpose, "custom_purpose": custom_purpose, "constraints": constraints},
        ensure_ascii=False,
    )
    return LLMMessage("system", prompt), LLMMessage("user", context)
