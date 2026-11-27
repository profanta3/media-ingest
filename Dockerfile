FROM python:3.13-alpine

# exiftool: photo metadata; tzdata: ZoneInfo("Europe/Berlin");
# chromaprint (fpcalc) + ffmpeg: beets chroma/AcoustID and replaygain plugins
RUN apk add --no-cache exiftool tzdata chromaprint ffmpeg

WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir ".[music]" \
    && rm -rf /build

ENV PYTHONUNBUFFERED=1
USER 568:568

ENTRYPOINT ["media-ingest"]
