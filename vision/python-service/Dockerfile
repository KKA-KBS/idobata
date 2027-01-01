FROM python:3.10-slim

WORKDIR /app

# Install necessary libraries
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# DocumentDB の証明書を確かめるための、AWS の認証局の証明書。MongoDB につなぐときは使わない。
ADD --chmod=644 https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /usr/local/share/rds-global-bundle.pem

RUN mkdir -p /data/chroma

# Start FastAPI server
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
