def main() -> None:
    """앱 요청을 받는 로컬 게이트웨이를 실행한다."""
    import uvicorn

    uvicorn.run("trip_app.gateway:app", host="127.0.0.1", port=8000, access_log=False)
