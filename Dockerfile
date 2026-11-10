# TRACE stress / real-time trading runner
# Includes all of json/ and input/ (and their child folders).

FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    ACCEPT_EULA=Y

WORKDIR /app

# ODBC Driver 18 for SQL Server (required by pyodbc)
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
        gnupg \
        apt-transport-https \
        unixodbc \
        unixodbc-dev \
        gcc \
        g++ \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
        | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
    && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" \
        > /etc/apt/sources.list.d/mssql-release.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
    && apt-get purge -y --auto-remove gcc g++ \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Application code
COPY realTime_Trading.py .
COPY process_json_testcases_Gem.py .
COPY process_json_testcases_Nemo.py .
COPY process_json_testcases_Rates.py .
COPY helper_Scripts/ ./helper_Scripts/

# Full testcase trees — every child folder under json/ and input/
COPY json/ ./json/
COPY input/ ./input/
COPY docker-entrypoint.sh ./docker-entrypoint.sh

RUN mkdir -p /app/logs \
    && chmod +x /app/docker-entrypoint.sh

# Do NOT auto-run realTime_Trading. Caller must pick gem / nemo / rates.
ENTRYPOINT ["sh", "/app/docker-entrypoint.sh"]
CMD []
