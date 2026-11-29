# Wandelt web/index.html vor jedem Build in src/web_ui.h um.
import os
try:
    Import("env")  # noqa: F821  (PlatformIO)
    root = env.subst("$PROJECT_DIR")  # noqa: F821
except NameError:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

src = os.path.join(root, "web", "index.html")
dst = os.path.join(root, "src", "web_ui.h")
with open(src, encoding="utf-8") as f:
    html = f.read()
out = ("// Automatisch erzeugt aus web/index.html - nicht von Hand bearbeiten\n"
       "#pragma once\n#include <pgmspace.h>\n"
       'const char INDEX_HTML[] PROGMEM = R"rawhtml(' + html + ')rawhtml";\n')
old = open(dst, encoding="utf-8").read() if os.path.exists(dst) else None
if old != out:
    with open(dst, "w", encoding="utf-8") as f:
        f.write(out)
    print("web_ui.h aktualisiert")
