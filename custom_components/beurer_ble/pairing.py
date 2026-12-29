# SPDX-License-Identifier: GPL-3.0-or-later
"""Temporary BlueZ pairing agent for devices that insist on a bonded link.

BlueZ asks an agent to confirm a pairing. Home Assistant OS has none, so pairing
through the local adapter fails with "Authentication Failed". ESPHome proxies pair
on their own and do not need this.
"""

# No "from __future__ import annotations" here: dbus_fast reads the D-Bus
# signatures from the annotations of the agent's methods.

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging

_LOGGER = logging.getLogger(__name__)

AGENT_PATH = "/org/beurer_ble/agent"
AGENT_INTERFACE = "org.bluez.Agent1"
MANAGER_INTERFACE = "org.bluez.AgentManager1"
# Lets BlueZ use "Just Works" as well as comparing a code shown on the scale.
CAPABILITY = "KeyboardDisplay"


def _make_agent(address: str):
    """Build the agent. It only answers for the device with this address."""
    from dbus_fast import DBusError
    from dbus_fast.service import ServiceInterface, method

    suffix = "dev_" + address.upper().replace(":", "_")

    def check(device: str, request: str) -> None:
        if not device.endswith(suffix):
            raise DBusError("org.bluez.Error.Rejected", "Not the device being paired")
        _LOGGER.debug("%s: pairing agent: %s", address, request)

    class PairingAgent(ServiceInterface):
        def __init__(self) -> None:
            super().__init__(AGENT_INTERFACE)

        @method()
        def Release(self):
            pass

        @method()
        def Cancel(self):
            _LOGGER.debug("%s: pairing agent: cancelled", address)

        @method()
        def RequestConfirmation(self, device: "o", passkey: "u"):  # noqa: F821
            check(device, "confirmation")

        @method()
        def RequestAuthorization(self, device: "o"):  # noqa: F821
            check(device, "authorization")

        @method()
        def AuthorizeService(self, device: "o", uuid: "s"):  # noqa: F821
            check(device, "service authorization")

        @method()
        def RequestPasskey(self, device: "o") -> "u":  # noqa: F821
            check(device, "passkey")
            _LOGGER.warning(
                "%s: the device wants a code typed in during pairing, which is not supported",
                address,
            )
            raise DBusError("org.bluez.Error.Rejected", "No passkey available")

    return PairingAgent()


@asynccontextmanager
async def pairing_agent(address: str | None) -> AsyncIterator[None]:
    """Answer BlueZ's pairing requests for one device while the block runs.

    Without BlueZ (e.g. only ESPHome proxies) the block simply runs without an agent.
    """
    bus = None
    if address:
        try:
            bus = await _register(address)
        except Exception as err:  # noqa: BLE001 - pairing may still work without the agent
            _LOGGER.debug("%s: no pairing agent: %r", address, err)
    try:
        yield
    finally:
        if bus is not None:
            # BlueZ drops the agent together with its connection.
            bus.disconnect()


async def _register(address: str):
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus

    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        bus.export(AGENT_PATH, _make_agent(address))
        for member, signature, body in (
            ("RegisterAgent", "os", [AGENT_PATH, CAPABILITY]),
            # bleak pairs on its own D-Bus connection, which only finds the default agent.
            ("RequestDefaultAgent", "o", [AGENT_PATH]),
        ):
            reply = await bus.call(
                Message(
                    destination="org.bluez",
                    path="/org/bluez",
                    interface=MANAGER_INTERFACE,
                    member=member,
                    signature=signature,
                    body=body,
                )
            )
            if reply is None or reply.message_type == MessageType.ERROR:
                raise RuntimeError(f"{member}: {reply and (reply.error_name, reply.body)}")
    except BaseException:
        bus.disconnect()
        raise
    return bus
