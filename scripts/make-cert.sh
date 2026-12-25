#!/usr/bin/env sh
# Generate a throw-away self-signed certificate for iot-ota-cdn.io.mi.com.
# Never commit the generated key/cert.
set -eu
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 \
  -keyout ota-key.pem -out ota-cert.pem \
  -subj "/CN=iot-ota-cdn.io.mi.com" \
  -addext "subjectAltName=DNS:iot-ota-cdn.io.mi.com"
echo "wrote ota-key.pem and ota-cert.pem"
