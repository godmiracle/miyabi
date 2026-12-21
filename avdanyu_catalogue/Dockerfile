FROM python:3.13-slim

WORKDIR /app
COPY server.py trailers.py dmm_series.py community.py month_crawler.py month_updates.py index_writer.py dedupe_index.py mgs_series.py cast_rules.json ./
ENV AVDANYU_DATA_DIR=/data AVDANYU_HOST=0.0.0.0 AVDANYU_PORT=8090
USER 65534:65534
EXPOSE 8090
CMD ["python", "-u", "server.py"]
