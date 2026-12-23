FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# Amazon RDS's public certificates, to be sure who we talk to when a customer keeps their database there.
# The folder is made first: --chmod would also apply to a folder ADD makes, and nobody could open it.
RUN mkdir -p /etc/ssl/qq
ADD --chmod=644 https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /etc/ssl/qq/amazon-rds.pem
COPY requirements.txt requirements-dev.txt ./
ARG DEV=0
RUN pip install --no-cache-dir -r $( [ "$DEV" = "1" ] && echo requirements-dev.txt || echo requirements.txt )
COPY . .
# /data holds the showroom passwords and files; production mounts volumes there, which take this ownership.
RUN useradd --uid 10001 --no-create-home qq && mkdir -p /data/secrets /data/storage && chown -R qq /app /data
USER qq
CMD ["uvicorn", "qq.apps:showroom_app", "--host", "0.0.0.0", "--port", "8000"]
