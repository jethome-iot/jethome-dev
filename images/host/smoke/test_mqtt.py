# Run by verify.sh beside test_xdist.py. paho-mqtt is pinned so a consumer can
# read a broker with it, and its version is a label the consumer tests its own pin
# against - so the installed package is compared with that label, not with itself.
# The label is not readable from inside a container: the build layer hands over
# PAHO_MQTT_VERSION, the ARG the label is written from, and the README's run
# against a published image hands over the label read by `docker inspect`. Unset
# fails rather than skips, so an invocation that forgot it cannot pass unchecked.
# The client is created with the callback API of the major installed - 2.x refuses
# a Client() without one - and nothing connects: no broker is needed or wanted.
import os
from importlib.metadata import version

import paho.mqtt.client as mqtt


def test_paho_mqtt_matches_its_label() -> None:
    expected = os.environ.get("PAHO_MQTT_VERSION")
    assert expected, "PAHO_MQTT_VERSION is unset - pass the image's dev.jethome.paho-mqtt.version"
    assert version("paho-mqtt") == expected, (version("paho-mqtt"), expected)


def test_paho_mqtt_client_is_created() -> None:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="jethome-dev-smoke")
    assert not client.is_connected()
