FROM python:3.12.16-alpine3.25@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN apk upgrade --no-cache && apk add --no-cache libseccomp
COPY requirements.lock /app/requirements.lock
RUN python -m pip install --only-binary=:all: --require-hashes -r requirements.lock \
    && python -m pip check && python -m pip uninstall -y pip
RUN addgroup -g 10001 auditor && adduser -D -H -u 10001 -G auditor auditor
COPY document_auditor /app/document_auditor
USER 10001:10001
CMD ["python", "-m", "document_auditor.web", "--container"]
