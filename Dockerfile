# volvo2mqtt-flat – volvo2mqtt (Dielee) + Login-Fix (PR #338) + flache MQTT-Topics + Web-GUI
FROM python:3.11-slim

WORKDIR /volvoAAOS2mqtt
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY /src .

ENV DATA_DIR=/data \
    WEB_PORT=8099 \
    MQTT_PREFIX=volvo \
    HA_DISCOVERY=false
VOLUME /data
EXPOSE 8099

HEALTHCHECK --interval=60s --timeout=5s --start-period=60s \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('WEB_PORT','8099')+'/api/state',timeout=4)" || exit 1

CMD [ "python", "-u", "./main.py" ]
