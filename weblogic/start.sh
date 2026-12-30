#!/bin/bash

TAG=26.1.0.0-generic-jdk21-ol8

cd -- "$(dirname -- "${BASH_SOURCE[0]}")" || exit 1

podman run -d -p 7001:7001 -p 9002:9002 \
    --name weblogic \
    -v "$PWD:/u01/oracle/properties:Z" \
    container-registry.oracle.com/middleware/weblogic:$TAG

