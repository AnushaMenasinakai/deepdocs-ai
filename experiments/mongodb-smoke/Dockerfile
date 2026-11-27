FROM python:3.13.15-slim-bookworm@sha256:2325bb286ec344af3e5898cc224b5844e2707ac6e26b1632516fd3edc84a5e26 AS application
COPY backend/requirements.txt /tmp/requirements.txt
RUN sed '/^sentence-transformers==/d' /tmp/requirements.txt > /tmp/application.txt \
    && pip install --no-cache-dir --only-binary=:all: -r /tmp/application.txt dnspython==2.8.0 \
    && pip check
COPY backend /workspace/backend
COPY experiments/mongodb-smoke /workspace/experiments/mongodb-smoke
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
WORKDIR /tmp
USER 10001:10001
CMD ["python", "/workspace/experiments/mongodb-smoke/application_acceptance.py"]

FROM python:3.13.15-slim-bookworm@sha256:2325bb286ec344af3e5898cc224b5844e2707ac6e26b1632516fd3edc84a5e26
RUN pip install --no-cache-dir --only-binary=:all: pymongo==4.18.1 dnspython==2.8.0 PyMuPDF==1.28.2 python-dotenv==1.2.3
WORKDIR /test
COPY backend/document_storage.py backend/storage_contract.py backend/storage_schema.py ./
COPY backend/gridfs_storage.py backend/storage_intents.py backend/storage_reconciliation.py backend/pdf_processing.py ./
COPY experiments/mongodb-smoke/smoke.py ./
COPY experiments/mongodb-smoke/lifecycle.py experiments/mongodb-smoke/budgets.py ./
COPY backend/usage_budgets.py backend/config.py ./
COPY backend/growth_limits.py backend/gridfs_growth.py backend/gridfs_growth_recovery.py backend/policy_readiness.py ./
COPY experiments/mongodb-smoke/combined.py ./
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
CMD ["python", "smoke.py"]
