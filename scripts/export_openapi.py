"""네트워크·lifespan 없이 OpenAPI 계약을 생성하거나 변경 여부를 확인한다."""

import argparse
import json
import sys
from pathlib import Path

# 스크립트를 다른 디렉터리에서 직접 실행해도 저장소의 앱을 사용한다.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pydantic_settings import PydanticBaseSettingsSource  # noqa: E402

from trip_app.core.config import Settings  # noqa: E402
from trip_app.main import create_app  # noqa: E402

SNAPSHOT = ROOT / "contracts" / "openapi.json"


class _OfflineSettings(Settings):
    """CLI의 배포 비밀·.env는 계약 생성의 입력으로 사용하지 않는다."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[Settings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


def generate_schema() -> dict:
    settings = _OfflineSettings(_env_file=None, app_env="test")
    application = create_app(settings)
    return application.openapi()


def render_schema() -> bytes:
    return (
        json.dumps(generate_schema(), ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="오프라인 OpenAPI 계약 생성·변경 검사")
    parser.add_argument("--check", action="store_true", help="파일을 쓰지 않고 계약 변경을 확인")
    args = parser.parse_args(argv)
    expected = render_schema()
    if args.check:
        try:
            actual = SNAPSHOT.read_bytes()
        except FileNotFoundError:
            actual = None
        if actual != expected:
            print(
                "OpenAPI 계약이 다릅니다. scripts/export_openapi.py로 다시 생성하세요.",
                file=sys.stderr,
            )
            return 1
        print("OpenAPI 계약이 일치합니다.")
        return 0
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_bytes(expected)
    print("contracts/openapi.json을 생성했습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
