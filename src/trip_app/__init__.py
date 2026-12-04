def main() -> None:
    """기본 로컬 서버 실행. 세부 옵션은 uvicorn CLI를 사용한다."""
    import uvicorn

    uvicorn.run("trip_app.main:app", host="127.0.0.1", port=8000, access_log=False)
