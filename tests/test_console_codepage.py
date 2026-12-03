"""Console programs' output in the right code page (issue #43: in Russian, the disk check's log in Super Optimizer read
"┬ёхую хфшэшў ЁрёяЁхфхыхэш"). Piped, chkdsk and pnputil write the ANSI code page (cp1251 in Russian), vssadmin and
ipconfig the OEM one (cp866), netsh UTF-8 and sfc UTF-16. Every line is read in the code page that makes real text.
Only sample bytes: nothing here runs a console program."""
import unittest
from unittest import mock

from stellarhub.engine import ps
from stellarhub.engine.optimizer import ConsoleStream

RU = [  # chkdsk's own lines (Russian Windows 11)
    "Тип файловой системы: NTFS.",
    "Этап 1. Проверка базовой структуры файловой системы...",
    "Обработано записей файлов: 1153792.",
    "Проверка файлов завершена.",
    "Windows проверила файловую систему и не обнаружила проблем.",
    "Всего на диске:    976 122 879 КБ.",
]
LATIN = [
    ("cp850", "cp1252", "La comprobación de archivos se completó. Fase 2: examinando la estructura de nombres de archivo..."),
    ("cp850", "cp1252", "Vérification des fichiers terminée. Étape 2 : examen de la structure des noms de fichiers."),
    ("cp850", "cp1252", "Überprüfung der Dateien abgeschlossen. Phase 2: Die Dateinamenverknüpfung wird überprüft."),
    ("cp852", "cp1250", "Sprawdzanie plików zakończone. Etap 2: sprawdzanie struktury nazw plików."),
    ("cp857", "cp1254", "Dosya doğrulaması tamamlandı. Aşama 2: dosya adı bağlantısı inceleniyor."),
]


class EachLineInTheRightCodePage(unittest.TestCase):
    def test_russian_in_either_code_page(self):
        for line in RU:
            for cp in ("cp1251", "cp866"):
                text, used = ps.console_text(line.encode(cp), ["cp866", "cp1251"])
                self.assertEqual((text, used), (line, cp))

    def test_the_mojibake_of_the_report_never_wins(self):
        raw = "Всего на диске".encode("cp1251")
        self.assertEqual(raw.decode("cp866"), "┬ёхую эр фшёъх")  # what the issue's screenshot showed
        self.assertGreater(ps.oddness(raw.decode("cp866")), ps.oddness(raw.decode("cp1251")))
        self.assertEqual(ps.oddness("Всего на диске"), 0)

    def test_latin_languages(self):
        for oem, ansi, line in LATIN:
            for cp in (oem, ansi):
                self.assertEqual(ps.console_text(line.encode(cp), [oem, ansi]), (line, cp), (cp, line))

    def test_utf8_and_ascii(self):
        self.assertEqual(ps.console_text("Сброс каталога Winsock выполнен.".encode("utf-8"), ["cp866", "cp1251"]),
                         ("Сброс каталога Winsock выполнен.", "utf-8"))
        self.assertEqual(ps.console_text(b"Stage 1: Examining basic file system structure ...", ["cp866", "cp1251"], prefer="cp1251"),
                         ("Stage 1: Examining basic file system structure ...", "cp1251"))

    def test_a_tie_keeps_the_code_page_used_before(self):
        raw = "Sí".encode("cp1252")
        self.assertEqual(ps.console_text(raw, ["cp850", "cp1252"], prefer="cp1252")[1], "cp1252")


class TheStreamOfALongCheck(unittest.TestCase):
    def feed(self, data, size=7):
        cs, ev = ConsoleStream("cp866", "cp1251"), []
        for i in range(0, len(data), size):  # chunks that cut lines (and \r\n) anywhere
            ev += cs.feed(data[i:i + size])
        return ev + cs.close()

    def test_chkdsk_in_russian(self):
        data = b"".join(l.encode("cp1251") + b"\r\n" for l in RU)
        self.assertEqual([t for k, t in self.feed(data) if k == "line"], RU)

    def test_progress_rewrites_and_mixed_code_pages(self):
        data = ("Ход выполнения: 10%\rХод выполнения: 55%\rХод выполнения: 100%\r\n").encode("cp1251") \
            + "Теневые копии не найдены.\r\n".encode("cp866")
        ev = self.feed(data, size=5)
        self.assertEqual([t for k, t in ev if k == "live"], ["Ход выполнения: 10%", "Ход выполнения: 55%"])
        self.assertEqual([t for k, t in ev if k == "line"], ["Ход выполнения: 100%", "Теневые копии не найдены."])

    def test_utf16_is_still_recognised(self):
        data = "Проверка 41%\r\nПроверка завершена.\r\n".encode("utf-16-le")
        self.assertEqual([t for k, t in self.feed(data, size=3) if k == "line"], ["Проверка 41%", "Проверка завершена."])

    def test_peek_reads_the_unfinished_line(self):
        cs = ConsoleStream("cp866", "cp1251")
        cs.feed("Этап 3. Проверка дескрипторов безопасности".encode("cp1251"))
        self.assertEqual(cs.peek(), "Этап 3. Проверка дескрипторов безопасности")


class RunReadsTheOemOutputPerLine(unittest.TestCase):
    def test_decode_oem_remembers_the_code_page(self):
        wide = {}
        with mock.patch.object(ps, "console_codecs", return_value=["cp866", "cp1251"]):
            self.assertEqual(ps._decode(RU[0].encode("cp1251"), "oem", wide), RU[0])
            self.assertEqual(wide["cp"], "cp1251")
            self.assertEqual(ps._decode("Готово.".encode("cp866"), "oem", wide), "Готово.")

    def test_a_wrong_utf8_guess_falls_back(self):
        with mock.patch.object(ps, "console_codecs", return_value=["cp866", "cp1251"]):
            self.assertEqual(ps._decode(RU[3].encode("cp1251"), "utf-8"), RU[3])



if __name__ == "__main__":
    unittest.main()
