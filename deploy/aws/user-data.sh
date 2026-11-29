#!/bin/bash
# EC2 user data (B18): paste this whole file in "Advanced details > User data" when launching
# the instance (Ubuntu 24.04). It runs once, as root, on the first boot.
# What it did: /var/log/cloud-init-output.log on the machine.
set -euxo pipefail

# 2 GB of swap: the image build and Postgres fit in 2 GB of RAM with room to spare.
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# Docker (engine + compose plugin) and the AWS CLI (reads the keys from Parameter Store).
curl -fsSL https://get.docker.com | sh
snap install aws-cli --classic

# The project, main branch, public repository.
git clone https://github.com/matheusfolettob/global-flight-disruption-monitor.git /opt/gfdm

# A service that runs scripts/cloud-start.sh at every boot.
cp /opt/gfdm/deploy/aws/gfdm.service /etc/systemd/system/gfdm.service
systemctl daemon-reload
systemctl enable gfdm
systemctl start gfdm || echo "gfdm did not start yet: see journalctl -u gfdm"
