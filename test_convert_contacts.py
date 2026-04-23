import tempfile
import textwrap
import unittest
from pathlib import Path

from convert_contacts import (
    build_output_path,
    parse_contacts,
    parse_tel_type,
    read_text_with_fallback,
    unfold_vcard_lines,
    write_vcard_3_0,
)


class ConvertContactsTests(unittest.TestCase):
    def test_unfold_and_parse_qp_name(self) -> None:
        content = "\n".join(
            [
                "BEGIN:VCARD",
                "VERSION:2.1",
                "N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=D0=98=D0=B2=D0=B0=",
                " =D0=BD=D0=BE=D0=B2;=D0=98=D0=B2=D0=B0=D0=BD;;;",
                "FN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=D0=98=D0=B2=D0=B0=D0=BD=",
                " =D0=BE=D0=B2 =D0=98=D0=B2=D0=B0=D0=BD",
                "TEL;CELL:+1 555 0100",
                "EMAIL;HOME:ivan@example.com",
                "END:VCARD",
            ]
        )

        lines = unfold_vcard_lines(content)
        contacts = parse_contacts(lines)

        self.assertEqual(len(contacts), 1)
        self.assertEqual(contacts[0].fn, "Иванов Иван")
        self.assertEqual(contacts[0].tels[0]["type"], "CELL")
        self.assertEqual(contacts[0].emails[0]["address"], "ivan@example.com")

    def test_parse_tel_type_variants(self) -> None:
        self.assertEqual(parse_tel_type("TYPE=HOME,VOICE"), "HOME")
        self.assertEqual(parse_tel_type("WORK;VOICE"), "WORK")
        self.assertEqual(parse_tel_type("PREF"), "CELL")

    def test_build_output_path_default(self) -> None:
        self.assertTrue(build_output_path("contacts.vcf", None).endswith("contacts_ios.vcf"))

    def test_cp1251_fallback_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "contacts.vcf"
            src.write_bytes("BEGIN:VCARD\nFN:Тест\nEND:VCARD\n".encode("cp1251"))
            text, encoding = read_text_with_fallback(str(src))
            self.assertIn("BEGIN:VCARD", text)
            self.assertEqual(encoding, "cp1251")

    def test_write_vcard_3_0(self) -> None:
        content = textwrap.dedent(
            """
            BEGIN:VCARD
            FN:John Doe
            TEL;HOME:+1 111
            EMAIL;WORK:john@example.com
            END:VCARD
            """
        ).strip()

        contacts = parse_contacts(unfold_vcard_lines(content))

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.vcf"
            write_vcard_3_0(contacts, str(out))
            data = out.read_text(encoding="utf-8")

        self.assertIn("VERSION:3.0", data)
        self.assertIn("N:Doe;John;;;", data)
        self.assertIn("EMAIL;TYPE=WORK:john@example.com", data)


if __name__ == "__main__":
    unittest.main()
