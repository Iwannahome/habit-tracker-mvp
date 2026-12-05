FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py habit_logic.py ./
COPY frontend ./frontend
ENV DB_PATH=/data/habits.db
EXPOSE 8000
COPY run.py ./
CMD ["python", "run.py"]
