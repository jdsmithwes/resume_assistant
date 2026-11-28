# Jam's Resume Tool - production image (runs on ECS Fargate behind CloudFront + ALB)
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    GRADIO_SERVER_NAME=0.0.0.0 \
    GRADIO_SERVER_PORT=7860 \
    GRADIO_ANALYTICS_ENABLED=False \
    HF_HOME=/opt/hf \
    LOCAL_DATA_DIR=/data

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the speech-to-text model into the image so the first voice note doesn't wait on a download.
ARG WHISPER_MODEL_SIZE=base.en
ENV WHISPER_MODEL_SIZE=${WHISPER_MODEL_SIZE}
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODEL_SIZE}', device='cpu', compute_type='int8')"

COPY app.py ./
COPY resume_ai ./resume_ai
COPY assets ./assets

# Run as an unprivileged user. /data holds saved resumes in single-user mode (mount a volume to keep them).
RUN useradd --create-home --uid 10001 app && mkdir -p /data && chown -R app /app /opt/hf /data
USER app
VOLUME ["/data"]

LABEL org.opencontainers.image.title="Jam's Resume Tool" \
      org.opencontainers.image.description="ATS-friendly resumes from your own words, powered by Claude. Bring your own Anthropic API key." \
      org.opencontainers.image.source="https://github.com/jdsmithwes/resume_assistant" \
      org.opencontainers.image.licenses="MIT"

EXPOSE 7860
CMD ["python", "app.py"]
