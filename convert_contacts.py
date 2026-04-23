from __future__ import annotations

import argparse
import os
import quopri
import re
import sys
from dataclasses import dataclass, field
from typing import Iterable

ENCODING_CANDIDATES = ("utf-8-sig", "utf-16", "cp1251", "latin-1")
DEFAULT_OUTPUT_SUFFIX = "_ios"


@dataclass
class Contact:
    n: str | None = None
    fn: str | None = None
    tels: list[dict[str, str]] = field(default_factory=list)
    emails: list[dict[str, str]] = field(default_factory=list)


def read_text_with_fallback(file_path: str) -> tuple[str, str]:
    with open(file_path, "rb") as source:
        raw = source.read()

    for encoding in ENCODING_CANDIDATES:
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue

        if "BEGIN:VCARD" in text.upper():
            return text, encoding

    # Last resort: decode in UTF-8 replacing invalid bytes so we still salvage data.
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


def unfold_vcard_lines(text: str) -> list[str]:
    # RFC 2425/2426 folding: lines beginning with space/tab continue previous line.
    unfolded: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r\n")
        if not line:
            continue

        if (line.startswith(" ") or line.startswith("\t")) and unfolded:
            continuation = line[1:]
            # Some exports mix vCard folding with QP soft breaks: "...=<CRLF> =D0..."
            # After unfolding this should become "...=D0...", not "...==D0...".
            if unfolded[-1].endswith("=") and continuation.startswith("="):
                continuation = continuation[1:]
            unfolded[-1] += continuation
        else:
            unfolded.append(line)

    return unfolded


def parse_property_line(line: str) -> tuple[str, str, str] | None:
    if ":" not in line:
        return None

    left, value = line.split(":", 1)
    if ";" in left:
        name, params = left.split(";", 1)
    else:
        name, params = left, ""

    return name.upper(), params, value


def extract_charset(params: str) -> str | None:
    match = re.search(r"(?:^|;)CHARSET=([^;]+)", params, flags=re.IGNORECASE)
    if not match:
        return None
    return match.group(1).strip().strip('"')


def decode_qp(value: str, params: str) -> str:
    decoded_bytes = quopri.decodestring(value.encode("utf-8"))
    preferred_charset = extract_charset(params)

    charsets_to_try = [c for c in [preferred_charset, "utf-8", "cp1251", "latin-1"] if c]
    for charset in charsets_to_try:
        try:
            return decoded_bytes.decode(charset)
        except (UnicodeDecodeError, LookupError):
            continue

    return decoded_bytes.decode("utf-8", errors="replace")


def sanitize_value(value: str) -> str:
    return value.replace("\r", "").replace("\n", "").replace("\x00", "").strip()


def parse_tel_type(params: str) -> str:
    upper = params.upper()
    type_values: list[str] = []

    type_match = re.search(r"(?:^|;)TYPE=([^;]+)", upper)
    if type_match:
        type_values.extend(part.strip() for part in type_match.group(1).split(",") if part.strip())

    for token in upper.split(";"):
        token = token.strip()
        if token and token not in {"PREF", "VOICE", "ENCODING=QUOTED-PRINTABLE"} and not token.startswith("TYPE=") and "=" not in token:
            type_values.append(token)

    for candidate in ("CELL", "HOME", "WORK", "MAIN", "FAX", "OTHER"):
        if candidate in type_values:
            return candidate

    return "CELL"


def parse_contacts(lines: Iterable[str]) -> list[Contact]:
    contacts: list[Contact] = []
    current: Contact | None = None

    for line in lines:
        normalized = line.strip()
        upper_line = normalized.upper()

        if upper_line == "BEGIN:VCARD":
            current = Contact()
            continue

        if upper_line == "END:VCARD":
            if current is not None:
                contacts.append(current)
            current = None
            continue

        if current is None:
            continue

        parsed = parse_property_line(normalized)
        if parsed is None:
            continue

        name, params, value = parsed

        if "ENCODING=QUOTED-PRINTABLE" in params.upper():
            value = decode_qp(value, params)

        value = sanitize_value(value)
        if not value:
            continue

        if name == "N":
            current.n = value
        elif name == "FN":
            current.fn = value
        elif name == "TEL":
            current.tels.append({"number": value, "type": parse_tel_type(params)})
        elif name == "EMAIL":
            current.emails.append({"address": value, "type": parse_tel_type(params)})

    return contacts


def fallback_n_from_fn(fn: str) -> str:
    parts = [part for part in fn.split(" ") if part]
    if len(parts) > 1:
        return f"{parts[-1]};{' '.join(parts[:-1])};;;"
    return f"{fn};;;;"


def write_vcard_3_0(contacts: list[Contact], output_path: str) -> None:
    with open(output_path, "w", encoding="utf-8", newline="\n") as target:
        for contact in contacts:
            target.write("BEGIN:VCARD\n")
            target.write("VERSION:3.0\n")

            if contact.n:
                target.write(f"N:{contact.n}\n")
            elif contact.fn:
                target.write(f"N:{fallback_n_from_fn(contact.fn)}\n")

            if contact.fn:
                target.write(f"FN:{contact.fn}\n")

            for tel in contact.tels:
                target.write(f"TEL;TYPE={tel['type']}:{tel['number']}\n")

            for email in contact.emails:
                target.write(f"EMAIL;TYPE={email['type']}:{email['address']}\n")

            target.write("END:VCARD\n")


def build_output_path(input_file: str, output_file: str | None) -> str:
    if output_file:
        return output_file

    base_name, ext = os.path.splitext(input_file)
    ext = ext if ext else ".vcf"
    return f"{base_name}{DEFAULT_OUTPUT_SUFFIX}{ext}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Convert VCard 2.1/legacy VCF exports to iOS/macOS-friendly VCard 3.0."
    )
    parser.add_argument("input_file", help="Path to input .vcf file")
    parser.add_argument(
        "-o",
        "--output",
        dest="output_file",
        help="Optional output file path (default: <input>_ios.vcf)",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if not os.path.exists(args.input_file):
        print(f"Error: File '{args.input_file}' not found.")
        return 1

    output_file = build_output_path(args.input_file, args.output_file)

    print(f"Reading from {args.input_file}...")
    text, detected_encoding = read_text_with_fallback(args.input_file)
    print(f"Detected input encoding: {detected_encoding}")

    lines = unfold_vcard_lines(text)
    contacts = parse_contacts(lines)

    if not contacts:
        print("Warning: No contacts found in the input file.")
        return 0

    print(f"Found {len(contacts)} contacts.")
    print(f"Writing to {output_file}...")

    try:
        write_vcard_3_0(contacts, output_file)
    except OSError as exc:
        print(f"Error writing to file {output_file}: {exc}")
        return 1

    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
