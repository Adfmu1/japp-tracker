FROM dhi.io/python:3.15.2-sfw-ent-dev

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}" \
    APP_ENV=development

WORKDIR /app

RUN python -m venv /opt/venv

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY japp.py .
COPY migrations ./migrations

EXPOSE 5000

CMD ["python", "-m", "flask", "--app", "japp", "run", "--host=0.0.0.0", "--port=5000"]
