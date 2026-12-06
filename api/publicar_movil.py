"""Publica una version nueva de una app movil (la del jefe o la de stock).

Sube el APK a Vercel Blob (almacenamiento persistente, el mismo de las fotos)
y registra la version en la base. La proxima vez que el jefe abra la app, le
va a ofrecer actualizarse sola.

Uso:
    python api/publicar_movil.py <ruta_apk> <version_codigo> <version_nombre> ["notas"]
    python api/publicar_movil.py --stock <ruta_apk> <version_codigo> <version_nombre> ["notas"]

Con --stock publica la app "Manarey Stock" (tabla movil_version_stock, que se
crea sola la primera vez); sin --stock, la app del jefe (tabla movil_version).

Ejemplo:
    python api/publicar_movil.py C:\\...\\Manarey-Jefe.apk 2 1.0.1 "Arreglo del buscador"

version_codigo: numero entero, mas alto = mas nuevo (tiene que coincidir con
el Config.versionCodigo con el que se compilo ese APK).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402

from models.db import get_connection, put_connection  # noqa: E402

BLOB_TOKEN = os.environ.get("BLOB_READ_WRITE_TOKEN", "")


def main():
    args = sys.argv[1:]
    stock = "--stock" in args
    args = [a for a in args if a != "--stock"]
    if len(args) < 3:
        print(__doc__)
        sys.exit(1)

    ruta_apk = args[0]
    version_codigo = int(args[1])
    version_nombre = args[2]
    notas = args[3] if len(args) > 3 else ""
    tabla = "movil_version_stock" if stock else "movil_version"
    archivo = "manarey-stock" if stock else "manarey-jefe"

    if not os.path.exists(ruta_apk):
        print(f"No existe el APK: {ruta_apk}")
        sys.exit(1)
    if not BLOB_TOKEN:
        print("Falta BLOB_READ_WRITE_TOKEN en el entorno.")
        sys.exit(1)

    with open(ruta_apk, "rb") as f:
        contenido = f.read()
    print(f"APK: {len(contenido) / 1_000_000:.1f} MB")

    # Subir a Vercel Blob. addRandomSuffix=1 para que cada version tenga su
    # propia URL y el celular no baje una cacheada.
    print("Subiendo a Vercel Blob...")
    ruta_blob = f"app-movil/{archivo}-{version_codigo}.apk"
    resp = requests.put(
        f"https://blob.vercel-storage.com/{ruta_blob}",
        data=contenido,
        headers={
            "Authorization": f"Bearer {BLOB_TOKEN}",
            "x-content-type": "application/vnd.android.package-archive",
            "x-add-random-suffix": "1",
            "x-api-version": "7",
        },
        timeout=180,
    )
    if resp.status_code >= 300:
        print(f"Fallo la subida ({resp.status_code}): {resp.text[:300]}")
        sys.exit(1)
    url = resp.json().get("url")
    print(f"Subido: {url}")

    conn = get_connection()
    try:
        cur = conn.cursor()
        if stock:
            cur.execute(
                """CREATE TABLE IF NOT EXISTS movil_version_stock (
                       id SERIAL PRIMARY KEY,
                       version_codigo INTEGER NOT NULL,
                       version_nombre TEXT NOT NULL,
                       url TEXT NOT NULL,
                       notas TEXT DEFAULT '',
                       obligatoria BOOLEAN DEFAULT FALSE,
                       creada TIMESTAMPTZ DEFAULT now()
                   )"""
            )
        # La tabla sale de una lista fija (nunca de lo que se escribe).
        cur.execute(
            f"""INSERT INTO {tabla}
               (version_codigo, version_nombre, url, notas)
               VALUES (%s, %s, %s, %s)""",
            (version_codigo, version_nombre, url, notas),
        )
        conn.commit()
        quien = "los celulares con Manarey Stock" if stock else "el jefe"
        print(
            f"Version {version_nombre} (codigo {version_codigo}) publicada.\n"
            f"La van a ver {quien} la proxima vez que abran la app."
        )
    finally:
        put_connection(conn)


if __name__ == "__main__":
    main()
