py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe main.py --setup
.\.venv\Scripts\python.exe main.py --search-company-careers
.\.venv\Scripts\python.exe main.py --run-all
.\.venv\Scripts\python.exe -m streamlit run dashboard\app.py --server.address 127.0.0.1
.\.venv\Scripts\python.exe -m pytest -q
