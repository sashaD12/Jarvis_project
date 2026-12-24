"""Run with ESP-IDF's Python. Credentials stay out of sources and firmware images."""
import csv
import ipaddress
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from getpass import getpass
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from jarvis.config.loader import load_settings
from jarvis.remote import PAIR_DIR, SERVER_NAME

PEM = serialization.Encoding.PEM


def create_pair(directory: Path) -> None:
    """Create a dedicated CA and exactly two identities. Do not retain the CA private key."""
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.glob("*.key")) or any(directory.glob("*.crt")):
        raise FileExistsError("Pair already exists")
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Jarvis private link")])

    def issue(name, key, usage=None):
        ca = usage is None
        builder = (
            x509.CertificateBuilder().subject_name(name).issuer_name(issuer)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1095))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)
            .add_extension(x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=ca, crl_sign=ca,
                encipher_only=None, decipher_only=None,
            ), True)
        )
        if not ca:
            builder = builder.add_extension(x509.ExtendedKeyUsage([usage]), False)
        if usage == ExtendedKeyUsageOID.SERVER_AUTH:
            builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(SERVER_NAME)]), False)
        return builder.sign(ca_key, hashes.SHA256()).public_bytes(PEM)

    (directory / "ca.crt").write_bytes(issue(issuer, ca_key))
    for role, name, usage in [
        ("server", SERVER_NAME, ExtendedKeyUsageOID.SERVER_AUTH),
        ("device", "headset", ExtendedKeyUsageOID.CLIENT_AUTH),
    ]:
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        (directory / f"{role}.crt").write_bytes(issue(subject, key, usage))
        (directory / f"{role}.key").write_bytes(key.private_bytes(
            PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ))


def settings(host: str, port: int, peer: str, ssid: str, password: str) -> dict[str, bytes]:
    host = host.strip().rstrip(".").lower()
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        if len(host) > 127 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        ):
            raise ValueError("Введите IPv4 или DNS-имя без протокола, пути и порта")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Проверьте headset.port")
    if not re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", peer):
        raise ValueError("Нужен адрес Bluetooth вида AA:BB:CC:DD:EE:FF")
    if not 1 <= len(ssid.encode()) <= 32 or not 8 <= len(password.encode()) <= 63:
        raise ValueError("Длина SSID 1–32 байта, пароля WPA2 8–63 байта")
    return {
        "host": host.encode() + b"\0", "port": port.to_bytes(2, "little"),
        "peer": bytes.fromhex(peer.replace(":", "")),
        "ssid": ssid.encode(), "password": password.encode(),
    }


def provision(directory: Path, values: dict[str, bytes]) -> None:
    if not (directory / "ca.crt").exists():
        create_pair(directory)
    with TemporaryDirectory(dir=directory) as tmp:
        folder = Path(tmp)
        with (folder / "pair.csv").open("w", newline="", encoding="ascii") as f:
            rows = csv.writer(f)
            rows.writerow(["key", "type", "encoding", "value"])
            rows.writerow(["jarvis", "namespace", "", ""])
            for key, data in values.items():
                rows.writerow([key, "data", "hex2bin", data.hex()])
            for key, file in [("ca", "ca.crt"), ("cert", "device.crt"), ("key", "device.key")]:
                rows.writerow([key, "data", "hex2bin", ((directory / file).read_bytes() + b"\0").hex()])
        subprocess.run([
            sys.executable, "-m", "esp_idf_nvs_partition_gen", "generate",
            "pair.csv", "pairing.bin", "0x6000",
        ], cwd=folder, check=True)
        (folder / "pairing.bin").replace(directory / "pairing.bin")


def main() -> None:
    host = input("DNS-имя или IPv4 сервера: ")
    peer = input("Bluetooth MAC гарнитуры (AA:BB:CC:DD:EE:FF): ").strip()
    ssid = input("Wi-Fi 2,4 ГГц, название сети: ")
    try:
        port = load_settings()["headset"]["port"]
        values = settings(host, port, peer, ssid, getpass("Пароль Wi-Fi: "))
        extra = input("Вторая сеть Wi-Fi, например домашняя (Enter — пропустить): ")
        if extra:
            alt_host = input("Адрес ПК в этой сети (Enter — прежний): ").strip() or host
            second = settings(alt_host, port, peer, extra, getpass("Пароль второй сети: "))
            for name in ("host", "ssid", "password"):
                values[name + "2"] = second[name]
    except ValueError as error:
        raise SystemExit(str(error)) from None
    provision(PAIR_DIR, values)
    print("Пара создана. Не передавайте pairing.bin и ключи другим людям.")
    print(r"Запустите Start_Jarvis_Server.bat --check, затем firmware\headset\idf.bat install COM5")
    print("Вместо COM5 укажите свой порт.")


if __name__ == "__main__":
    main()
