from bbq.decoder import Frame, decode, decode_bytes, encode

# Fixture from Theengs decoder tests/BLE/test_ble.cpp (IBT-4XS, aa:bb:cc:dd:ee:ff).
THEENGS_HEX = "00000000aabbccddeeff04010401fa00fa00"
# Fixture from inkbird-ble tests/test_parser.py::test_ibbq_4.
INKBIRD_BLE = {0: b"\x00\x000\xe2\x83}\xb5\x02\x04\x01\xfa\x00\x04\x01\xfa\x00"}


def test_theengs_fixture():
    frame = decode_bytes(bytes.fromhex(THEENGS_HEX))
    assert frame is not None
    assert frame.probes == (26.0, 26.0, 25.0, 25.0)
    assert frame.payload_mac == "AA:BB:CC:DD:EE:FF"
    assert frame.matches_address("aa:bb:cc:dd:ee:ff")


def test_inkbird_ble_fixture():
    frame = decode(INKBIRD_BLE)
    assert frame is not None
    assert frame.probes == (26.0, 25.0, 26.0, 25.0)


def test_theengs_fixture_with_empty_socket():
    # Theengs test_ble.cpp second IBT-4XS capture; its expected output has no tempc2.
    frame = decode_bytes(bytes.fromhex("00000000aabbccddeeff0401f6ff58021202"))
    assert frame.probes == (26.0, None, 60.0, 53.0)


def test_real_device_empty_sockets_are_unplugged():
    # Seen on the user's IBT-4XS: only probe 2 plugged in, the others read 0xFFF6.
    data = bytes.fromhex("00000000aabbccddeeff" + "f6ff" + "1801" + "f6ff" + "f6ff")
    frame = decode_bytes(data)
    assert frame.probes == (None, 28.0, None, None)
    assert frame.has_probe


def test_empty_thermometer_does_not_count_as_a_probe():
    data = bytes.fromhex("00000000aabbccddeeff" + "f6ff" * 4)
    assert not decode_bytes(data).has_probe


def test_unplugged_probe_is_none():
    data = bytes.fromhex("00000000aabbccddeeff0401ffff5802ffff")
    frame = decode_bytes(data)
    assert frame.probes == (26.0, None, 60.0, None)
    assert frame.has_probe


def test_all_unplugged():
    frame = decode(encode((None, None, None, None)))
    assert frame.probes == (None, None, None, None)
    assert not frame.has_probe


def test_other_negative_readings_kept():
    frame = decode(encode((-0.9, -1.1, -12.5, 0.0)))
    assert frame.probes == (-0.9, -1.1, -12.5, 0.0)


def test_sub_zero_kept():
    # inkbird-ble test_ibbq_4_sub_zero_probe: 0xFFCE is -5.0 C, not "no probe".
    frame = decode({0: b"\x00\x000\xe2\x83}\xb5\x02\xce\xff\xfa\x00\x04\x01\xfa\x00"})
    assert frame.probes[0] == -5.0


def test_implausible_values_dropped():
    frame = decode(encode((600.0, -60.0, 499.9, -49.9)))
    assert frame.probes == (None, None, 499.9, -49.9)


def test_rejects_other_company_ids_and_lengths():
    # Generic 18-byte Inkbird sensors use company id 9289.
    assert decode({9289: bytes(16)}) is None
    assert decode({0: bytes(15)}) is None
    assert decode({0: bytes(17)}) is None
    # Company id 0 but non-zero bytes 2-3.
    assert decode({0: b"\x01\x00" + bytes(14)}) is None
    assert decode({}) is None
    assert decode(None) is None


def test_apple_style_data_ignored():
    assert decode({76: bytes.fromhex("1005031c0a1b2c3d4e5f60")}) is None


def test_picks_matching_entry_among_several():
    data = {76: b"\x10\x05", **encode((50.0, None, None, None))}
    assert decode(data).probes[0] == 50.0


def test_reversed_mac_matches():
    frame = Frame(probes=(None,) * 4, payload_mac="FF:EE:DD:CC:BB:AA")
    assert frame.matches_address("AA:BB:CC:DD:EE:FF")
    assert not frame.matches_address("11:22:33:44:55:66")
    # macOS reports a UUID instead of a MAC.
    assert not frame.matches_address("6F1C2D3E-0000-0000-0000-000000000000")


def test_encode_roundtrip():
    probes = (21.5, None, 110.2, -3.0)
    assert decode(encode(probes)).probes == probes
