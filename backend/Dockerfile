FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt requirements-dev.txt ./
ARG DEV=0
RUN pip install --no-cache-dir -r $( [ "$DEV" = "1" ] && echo requirements-dev.txt || echo requirements.txt )
COPY . .
RUN useradd --uid 10001 --no-create-home qq && chown -R qq /app
USER qq
CMD ["uvicorn", "qq.apps:showroom_app", "--host", "0.0.0.0", "--port", "8000"]
