# Спільний образ інструментів для ПР-3: захоплення трафіку і клієнти протоколів.
# tshark/tcpdump у контейнері заміняють десктопний Wireshark, якого немає на хості.
FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive
# install-setuid=false: dumpcap без setuid, бо контейнер і так іде з NET_ADMIN
RUN echo "wireshark-common wireshark-common/install-setuid boolean false" | debconf-set-selections \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      tcpdump tshark curl iproute2 iputils-ping ca-certificates \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir aiocoap paho-mqtt pika requests

WORKDIR /work
