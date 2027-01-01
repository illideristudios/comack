FROM python:3.11-slim

WORKDIR /app

# Install system dependencies (build-essential, fonts)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    fonts-dejavu-core \
    libgomp1 \
    ffmpeg \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server/ /app/server/
COPY simulator/ /app/simulator/
# The hardware profiles the onboarding wizard prefills from.
COPY presets/ /app/presets/

ENV PYTHONUNBUFFERED=1
# Model weights and the scrambler's NLTK corpus are downloaded on first use.
# Keep them on the /app/data volume so recreating the container does not
# download them again (or lose them on a host that is offline by then).
ENV HF_HOME=/app/data/cache/huggingface
ENV NLTK_DATA=/app/data/cache/nltk_data

# No HOST / PORT here: `python -m server` binds the HOST and PORT settings
# from the mounted .env, so the file is the one place to change them.
EXPOSE 8000

# NLTK only downloads into a directory that already exists, and the volume is
# mounted after the image is built, so the cache directories are made at start.
ENTRYPOINT ["/bin/sh", "-c", "mkdir -p \"$HF_HOME\" \"$NLTK_DATA\" && exec \"$@\"", "--"]
CMD ["python", "-m", "server"]
