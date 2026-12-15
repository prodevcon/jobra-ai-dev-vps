# Lizenz und Herkunft

[Jobra AI-Dev](../README.md) · [MIT-Lizenz](../LICENSE) · [Mitgelieferte Skills](workspace.md#mitgelieferte-skills)

**Autor** · Jonat Brander (prodevcon)

Jobra AI-Dev steht unter der [MIT-Lizenz](../LICENSE). Übernommene Bestandteile behalten ihre eigene Lizenz. Die Lizenztexte liegen jeweils beim Bestandteil.

| Bestandteil im Repository | Herkunft | Lizenz |
|---|---|---|
| Korrekturen am [Aufgabenboard](../hub/README.md) und an der [T3-Brücke](../workspace/bridge.mjs) | Aus einer eigenständigen Variante dieses Hubs vom selben Autor zurückgeführt | [MIT](../LICENSE) |
| [config/sandbox](../config/sandbox/README.md) mit Seccomp- und AppArmor-Profil | [Moby Profiles](https://github.com/moby/profiles/tree/a0fa70805f742f7da15b367770d802ea2a86c68b), angepasst | [Apache 2.0](../config/sandbox/LICENSE). Die Änderungen sind in der dortigen README beschrieben. |
| Skill `t3-sol-loop` | [tstack](https://github.com/t3dotgg/tstack/tree/1085050), bis auf Name und Auslöser unverändert | [MIT](../workspace/skills/t3-sol-loop/LICENSE) |
| Sieben Skills `ponytail*` | [Ponytail](https://github.com/DietrichGebert/ponytail/tree/4b36f09c2754e7663f93afe1ee8b79b684e59356), unverändert | MIT, `LICENSE` im jeweiligen Skill-Ordner |
| `hub/static/vendor/markdown-it.min.js` | [markdown-it](https://github.com/markdown-it/markdown-it) 15.0.3 mit mdurl, uc.micro, entities, linkify-it und punycode.js | MIT, entities unter BSD-2-Clause. Alle Texte stehen im Dateikopf. |

Der Build lädt T3 Code (MIT), Codex CLI (Apache 2.0), Context7 MCP (MIT), Ponytail (MIT), Tailscale (BSD-3-Clause) und Claude Code. Claude Code ist nicht quelloffen und unterliegt den Nutzungsbedingungen von Anthropic. Das gilt ebenso für ein später installiertes Antigravity und die Bedingungen von Google. Baue die Images für den eigenen Gebrauch und gib sie nicht öffentlich weiter. Anmeldedaten für die Agenten werden nach der Anmeldung separat im Volume `profiles` gespeichert. Schütze auch dessen Sicherungskopien.

Jobra AI-Dev ist ein unabhängiges Projekt. Es steht in keiner Verbindung zu den Herstellern von T3 Code, Codex, Claude Code, Antigravity oder Tailscale. Produkt- und Firmennamen gehören ihren jeweiligen Inhabern und dienen hier nur der Beschreibung.
