# Sandbox des Workspace

Die Profile basieren auf [Moby Profiles](https://github.com/moby/profiles/tree/a0fa70805f742f7da15b367770d802ea2a86c68b) unter der [Apache-Lizenz 2.0](LICENSE). Copyright The Moby Authors.

- [seccomp.json](seccomp.json) übernimmt `seccomp/default.json` dieser Revision. Die zusätzlichen, mit `Workspace sandbox` markierten Regeln erlauben die benötigten Flagkombinationen von `clone` und `unshare` sowie `mount`, `umount2`, `pivot_root` und `chroot`. Der Workspace erhält keine Linux-Capabilities.
- [aidev-workspace-v1](aidev-workspace-v1) basiert auf `apparmor/template.go`. Die Mount-Regeln sind auf die Dateisystemansicht von Bubblewrap zugeschnitten. Das benannte Profil gilt für den Workspace-Container und alle darin ausgeführten Prozesse. Die übrigen Container verwenden weiterhin die Standardprofile.

Bei Änderungen am Profil den Prüfsummenabgleich im [Installer](../../scripts/install-workspace-profile.sh) aktualisieren und die [Sandbox-Prüfung](../../tests/sandbox.sh) sowie den T3-Browser nach dem Neubau testen. Das Profil wird beim Installieren auf dem Docker-Host abgelegt und bei einem Neustart durch AppArmor geladen.
