FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY dsx_insights/ ./dsx_insights/
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir .
EXPOSE 8095
CMD ["python", "-m", "uvicorn", "dsx_insights.app:app", "--host", "0.0.0.0", "--port", "8095"]
