"""exe(데스크톱) 실행용 진입점.

웹 앱(app.py)은 그대로 두고, 여기서만
  - DB 위치를 exe 옆 todo.db 로 지정하고
  - 비어 있는 포트를 골라 서버를 켠 뒤
  - 브라우저를 자동으로 연다.

개발 중에는 `python app.py`, exe 빌드는 build_exe.bat 을 사용.

옵션:
  --no-browser   브라우저를 자동으로 열지 않음
"""

import logging
import os
import socket
import sys
import threading
import webbrowser

HOST = "127.0.0.1"
PREFERRED_PORT = 5000


def data_dir():
    """exe로 실행 중이면 exe가 있는 폴더, 아니면 이 파일이 있는 폴더."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def free_port():
    """5000번이 비어 있으면 5000, 아니면 아무 빈 포트."""
    for port in (PREFERRED_PORT, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((HOST, port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("사용할 수 있는 포트가 없습니다.")


def main():
    # app.py 는 import 시점에 TODO_DB 환경변수로 DB 위치를 정하므로 import 전에 설정
    os.environ.setdefault("TODO_DB", os.path.join(data_dir(), "todo.db"))

    from werkzeug.serving import make_server

    from app import app

    # 요청마다 찍히는 로그는 숨김 (콘솔을 깔끔하게)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)

    port = free_port()
    url = f"http://{HOST}:{port}/"
    server = make_server(HOST, port, app, threaded=True)

    print("=" * 50)
    print("  할 일 목록")
    print(f"  주소   : {url}")
    print(f"  데이터 : {os.environ['TODO_DB']}")
    print("  이 창을 닫거나 Ctrl+C 를 누르면 종료됩니다.")
    print("=" * 50, flush=True)

    if "--no-browser" not in sys.argv[1:]:
        threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
