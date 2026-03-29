#!/bin/bash
# Generate a self-signed TLS certificate for development
# Run once before starting the server

openssl req -x509 \
  -newkey rsa:2048 \
  -keyout key.pem \
  -out cert.pem \
  -days 365 \
  -nodes \
  -subj "/CN=QuizServer/O=Dev/C=IN"

echo ""
echo "Generated cert.pem and key.pem"
echo "Place both files in the same directory as server.py"
