FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /chromapi

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# polars-bio for POST /exports/regions, without its pyarrow<25 pin (see requirements-regions.txt)
COPY requirements-regions.txt .
RUN pip install --no-cache-dir --no-deps -r requirements-regions.txt

COPY . .

EXPOSE 12000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "12000"]
