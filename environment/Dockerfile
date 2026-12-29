FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY gridshift /app/gridshift
COPY tools /app/tools

# Deterministic synthetic legacy exports (426 files, 1,000 series, 12,696 hourly rows).
RUN python /app/tools/gen_legacy.py --out /app/legacy > /app/legacy_build.log && mkdir -p /app/out

ENV GRIDSHIFT_DSN=postgresql://gridshift@db:5432/gridshift \
    GRIDSHIFT_LEGACY_DIR=/app/legacy \
    GRIDSHIFT_OUT_DIR=/app/out

CMD ["bash"]
