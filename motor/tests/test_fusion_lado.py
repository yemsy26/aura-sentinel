"""m4287 (m4285 git_conflicto): tras un commit rechazado, el modelo repitió el merge con --strategy-option=theirs. Git
resuelve así los conflictos quedándose con un lado y hace el commit solo: la comprobación del merge no llegaba a correr."""
import unittest

from test_fusion_cierre import AJUSTES, MAIN, TestCierreConGit

from agente.fusion import descarta_un_lado

SI = ["git merge --strategy-option=theirs ajustes --no-edit", "git merge -X theirs ajustes", "git merge -Xours ajustes",
      "git merge ajustes -X theirs", "git merge --strategy-option ours ajustes", 'git merge -X "theirs" ajustes',
      "git merge -s ours ajustes", "git merge --strategy=ours ajustes", "git pull -X theirs", "git rebase -X ours main",
      "git cherry-pick -X theirs abc123", "git -c user.name=x merge -X theirs ajustes", "git add -A && git merge -Xtheirs ajustes",
      'git merge -m "traer ajustes" -X theirs ajustes', 'cmd /c "git merge -X theirs ajustes"']
NO = ["git merge ajustes --no-edit", "git merge --abort", "git merge --continue", "git merge -X ignore-space-change ajustes",
      "git merge -s ort ajustes", "git cherry-pick -x abc123", "git cherry-pick -s abc123", "git checkout --theirs config.json",
      'git commit -m "merge sin -X theirs"', 'git merge ajustes -m "no usar -X theirs aqui"', "git merge theirs",
      "echo git merge -X theirs ajustes", "git log -S theirs", "git merge ajustes && grep -X theirs notas.txt"]


class TestReconocedorDeLado(unittest.TestCase):
    def test_descartan_un_lado(self):
        for c in SI:
            with self.subTest(c=c):
                self.assertTrue(descarta_un_lado(c))

    def test_no_descartan(self):
        for c in NO:
            with self.subTest(c=c):
                self.assertFalse(descarta_un_lado(c))


class TestLadoConGit(TestCierreConGit):
    def test_por_las_dos_vias_se_rechaza_sin_ejecutarse(self):
        antes = self.cabeza()
        for r in (self.h.ejecutar("git merge --strategy-option=theirs ajustes --no-edit"),
                  self.h.git("otro", comando="merge -X theirs ajustes --no-edit")):
            self.assertTrue(r.startswith("RECHAZADO"), r)
        self.assertEqual(self.cabeza(), antes)
        self.assertFalse(self.fusion_en_curso())
        self.assertEqual((self.dir / "config.json").read_text(encoding="utf-8"), MAIN)

    def test_a_la_tercera_se_hace_con_aviso(self):
        for _ in range(2):
            self.assertTrue(self.h.ejecutar("git merge -X theirs ajustes --no-edit").startswith("RECHAZADO"))
        r = self.h.git("otro", comando="merge -X theirs ajustes --no-edit")
        self.assertIn("[AVISO: git resolvió", r)
        self.assertIn('"color": "verde"', (self.dir / "config.json").read_text(encoding="utf-8"))

    def test_no_gasta_los_rechazos_del_commit_y_se_reinicia_por_tarea(self):
        self.h.ejecutar("git merge -X theirs ajustes")
        self.assertEqual((self.h.fusion_rechazos, self.h.lado_rechazos), (0, 1))
        self.h.nueva_tarea()
        self.assertEqual(self.h.lado_rechazos, 0)
        self.merge_resuelto_mal()
        self.assertEqual((self.dir / "config.json").read_text(encoding="utf-8"), AJUSTES)


# las pruebas heredadas ya corren en test_fusion_cierre
for _nombre in [n for n in dir(TestCierreConGit) if n.startswith("test_")]:
    setattr(TestLadoConGit, _nombre, None)
del TestCierreConGit

if __name__ == "__main__":
    unittest.main()
