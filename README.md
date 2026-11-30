# todo-list-app

Flask + SQLite로 만든 간단한 웹 할 일 목록 앱입니다.

## 기능
- 할 일 추가 / 수정 / 삭제
- 완료 체크 (토글)
- 필터: 전체 · 진행 중 · 완료
- 완료 항목 한 번에 지우기
- **우선순위** (높음 · 보통 · 낮음) — 색깔 배지로 표시
- **마감일** — `오늘`, `내일`, `D-3`, `2일 지남`(빨간색)으로 표시
- **반복** (매일 · 매주 · 매월 · 매년) — 완료하면 다음 마감일로 새 항목이 자동 생성되고, 완료를 취소하면 그 항목은 다시 사라짐
- 정렬: 미완료 → 마감일 빠른 순 → 우선순위 높은 순
- 데이터는 `todo.db`(SQLite)에 저장되어 서버를 재시작해도 유지됩니다

## 실행 방법 (Windows)
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```
브라우저에서 http://127.0.0.1:5000 을 여세요.

## 구조
```
app.py               # Flask 앱 (라우트 + DB)
templates/index.html # 화면
static/style.css     # 스타일
```
