# Troubleshooting

Part of the [BACpack guide](README.md).

## A device does not answer Who-Is

1. Open the device's **Traffic** tab and send a Who-Is.  With no `who-is` line, check the network with the steps below.  With a `who-is` that covers this device and no `i-am` after it, report a bug.
2. Client on another subnet: make a device a BBMD and register the client as a foreign device ([how](sharing-the-bacnet-port.md#3-another-port-foreign-device-registration)).
3. BACpack in a NAT VM: use a bridged adapter, or forward host UDP 47808 to the guest, allow it inbound on the host and point the client at the host's IP.
4. Firewall: the installers open only UDP 47808 ([other ports](sharing-the-bacnet-port.md#the-firewall)).
5. Check that the device's bind address and mask match the network adapter.
