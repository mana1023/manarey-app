"""Servidor de la app "Manarey Stock" (celulares de los jefes y de los locales).

La app hace lo mismo que Gestionar Stock de la PC y por eso usa LAS MISMAS
funciones de ``models/`` (sumar/restar, transferir, editar datos, precio,
estado, combos, historial y deshacer). Así no hay dos reglas distintas: lo
que se arregla en la PC queda arreglado acá.

Para que la app sea rápida:
- ``/sa/todo`` trae TODO el stock de todos los locales en un solo pedido
  (comprimido). La app lo guarda y busca/filtra sin volver a preguntar.
- Cada cambio devuelve las filas que tocó, así la app se actualiza sola sin
  recargar la lista entera.
- Lo que tarda más (reservas y encargos) va aparte en ``/sa/extras``.
- ``/sa/todo`` y ``/sa/extras`` se tienen ARMADOS en memoria y un hilo los
  rehace solo cuando algo cambia en la base: el celular no espera a que el
  servidor consulte la base (que está en otro país). Si lo que tiene el
  celular ya está al día (misma huella/ETag), no baja nada.

Seguridad: se entra con el MISMO usuario y contraseña del programa de la PC
(tabla ``usuarios``).
- Administradores: ven y cambian todo.
- Locales: solo consultan precios y stock y arman boletas, que llegan a la
  PC de su local para imprimirlas (``/sa/boletas``). No pueden cambiar nada.
El servidor le da al celular una "sesión" firmada; si le cambian la
contraseña a ese usuario en la PC, la sesión deja de servir sola.
La app del jefe (token MANAREY_API_TOKEN) sigue entrando como administrador.
"""
import base64
import gzip
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
)

from api import fotos as ft
from models.db import get_connection, put_connection

logger = logging.getLogger(__name__)

_TOKENS = [t for t in (os.environ.get("MANAREY_API_TOKEN", ""),) if t]
_EXIGIR = os.environ.get("MANAREY_ENTORNO", "").lower() == "produccion"

# Clave para firmar las sesiones. Sale de una variable que Render ya tiene
# (así no se cierran las sesiones cada vez que el servidor se duerme). Sin
# ninguna, en la PC de prueba se inventa una (las sesiones duran hasta
# reiniciar).
_BASE_SECRETO = os.environ.get("MANAREY_STOCK_SECRETO") or os.environ.get(
    "MANAREY_API_TOKEN", ""
)
_SECRETO = (
    hashlib.sha256(b"manarey-stock-sesion|" + _BASE_SECRETO.encode("utf-8")).digest()
    if _BASE_SECRETO
    else (None if _EXIGIR else secrets.token_bytes(32))
)
_DURACION = 120 * 24 * 3600  # 4 meses sin tener que volver a entrar

# Si alguien prueba contraseñas al azar, se lo frena: 10 errores en 15
# minutos desde la misma conexión y tiene que esperar; si entre todos suman
# 100, se frena a todos un rato.
_FALLOS: Dict[str, List[float]] = {}
_MAX_FALLOS = 10
_MAX_FALLOS_TOTAL = 100
_VENTANA = 15 * 60


def _ip(request: Request) -> str:
    # Render agrega la IP real AL FINAL de X-Forwarded-For; lo de adelante
    # lo puede inventar cualquiera.
    reenviada = request.headers.get("x-forwarded-for", "")
    if reenviada:
        return reenviada.split(",")[-1].strip()
    return request.client.host if request.client else "?"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _firma(cuerpo: str) -> str:
    return _b64(hmac.new(_SECRETO, cuerpo.encode("ascii"), hashlib.sha256).digest())


def _huella(guardada: str) -> str:
    """Resumen de la contraseña guardada: si la cambian, la sesión vence."""
    return hashlib.sha256(("huella|" + (guardada or "")).encode("utf-8")).hexdigest()[
        :16
    ]


def _rol(role: str) -> str:
    return "admin" if str(role or "").strip().lower() == "admin" else "local"


# Usuarios de la base, para no consultarla en cada pedido (1 minuto).
_USUARIOS: Dict[str, Any] = {"t": 0.0, "datos": {}}


def _usuarios(forzar: bool = False) -> Dict[str, tuple]:
    if not forzar and time.time() - _USUARIOS["t"] < 60:
        return _USUARIOS["datos"]
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT username, password, role, local FROM usuarios")
        datos = {
            str(u): (_rol(r), (l or "").strip(), _huella("" if p is None else str(p)))
            for u, p, r, l in cur.fetchall()
            if u
        }
        conn.rollback()
    finally:
        put_connection(conn)
    _USUARIOS.update(t=time.time(), datos=datos)
    return datos


def _sesion_de(token: str) -> Optional[dict]:
    partes = (token or "").split(".")
    if _SECRETO is None or len(partes) != 3 or partes[0] != "s1":
        return None
    if not hmac.compare_digest(_firma(f"s1.{partes[1]}"), partes[2]):
        return None
    try:
        d = json.loads(_unb64(partes[1]))
    except Exception:
        return None
    if time.time() - float(d.get("t") or 0) > _DURACION:
        return None
    try:
        actual = _usuarios().get(d.get("u"))
    except Exception:
        logger.exception("No se pudieron leer los usuarios")
        actual = (d.get("r"), d.get("l"), d.get("h"))  # sin base, vale la firma
    if not actual or actual != (d.get("r"), d.get("l"), d.get("h")):
        return None  # lo borraron, le cambiaron la contraseña, el rol o el local
    return {"usuario": d["u"], "rol": d["r"], "local": d["l"]}


def auth_stock(request: Request, authorization: str = Header(default="")) -> dict:
    dado = authorization[7:] if authorization.startswith("Bearer ") else ""
    if dado and any(
        hmac.compare_digest(dado.encode("utf-8"), t.encode("utf-8")) for t in _TOKENS
    ):
        sesion = {"usuario": "", "rol": "admin", "local": ""}
    else:
        sesion = _sesion_de(dado) if dado.startswith("s1.") else None
    if sesion is None:
        if _SECRETO is None and not _TOKENS:
            raise HTTPException(503, "API sin configurar")
        raise HTTPException(401, "Tu sesión venció. Entrá de nuevo con tu usuario.")
    request.state.sesion = sesion
    return sesion


def auth_admin(request: Request, authorization: str = Header(default="")) -> dict:
    sesion = auth_stock(request, authorization)
    if sesion["rol"] != "admin":
        raise HTTPException(
            403,
            "Tu usuario es de local: puede ver precios y armar boletas, no cambiar el stock.",
        )
    return sesion


# Entrar (sin sesión), lo que ve cualquiera que entró, y lo que solo pueden
# hacer los administradores.
def _avisar_despues():
    """Después de cada cambio hecho desde el celular, se rehace la lista
    armada en memoria (así los otros celulares lo ven enseguida)."""
    try:
        yield
    finally:
        _avisar_cambio()


router_libre = APIRouter(prefix="/sa")
router = APIRouter(prefix="/sa", dependencies=[Depends(auth_stock)])
router_admin = APIRouter(
    prefix="/sa", dependencies=[Depends(auth_admin), Depends(_avisar_despues)]
)


def _clave_ok(dada: str, guardada: str) -> bool:
    """Igual que el programa de la PC: bcrypt, o texto plano (usuarios viejos)."""
    if not guardada:
        return False
    if guardada.startswith("$2"):
        from models import auth as auth_mod

        return auth_mod.verify_password(dada, guardada)
    return hmac.compare_digest(dada.encode("utf-8"), guardada.encode("utf-8"))


@router_libre.post("/login")
def login(request: Request, datos: dict):
    if _SECRETO is None:
        raise HTTPException(503, "API sin configurar")
    ip = _ip(request)
    ahora = time.time()
    fallos = [t for t in _FALLOS.get(ip, []) if ahora - t < _VENTANA]
    total = sum(1 for ts in _FALLOS.values() for t in ts if ahora - t < _VENTANA)
    if len(fallos) >= _MAX_FALLOS or total >= _MAX_FALLOS_TOTAL:
        raise HTTPException(
            429,
            "Demasiados intentos con una contraseña equivocada. Esperá unos minutos.",
        )
    usuario = " ".join(str(datos.get("usuario") or "").split())
    clave = str(datos.get("clave") or "")
    if not usuario or not clave:
        raise HTTPException(400, "Escribí el usuario y la contraseña.")

    conn = get_connection()
    try:
        cur = conn.cursor()
        # El celular pone mayúscula al principio solo: no importa cómo se escriba.
        cur.execute(
            "SELECT username, password, role, local FROM usuarios "
            "WHERE LOWER(TRIM(username)) = LOWER(%s) ORDER BY (username = %s) DESC, id",
            (usuario, usuario),
        )
        filas = cur.fetchall()
        conn.rollback()
    finally:
        put_connection(conn)

    elegido = None
    for u, p, r, l in filas:
        guardada = "" if p is None else str(p)
        if _clave_ok(clave, guardada) or (
            clave != clave.strip() and _clave_ok(clave.strip(), guardada)
        ):
            elegido = (u, guardada, r, (l or "").strip())
            break
    if elegido is None:
        if len(_FALLOS) > 5000:
            _FALLOS.clear()
        _FALLOS[ip] = fallos + [ahora]
        logger.info("Login de la app de stock fallido para %r", usuario[:40])
        raise HTTPException(401, "Usuario o contraseña incorrectos.")
    _FALLOS.pop(ip, None)

    u, guardada, r, su_local = elegido
    rol = _rol(r)
    if rol == "local" and (not su_local or _oculto(su_local)):
        raise HTTPException(403, "Ese usuario no tiene un local que use la app.")
    _usuarios(forzar=True)
    cuerpo = _b64(
        json.dumps(
            {"u": u, "r": rol, "l": su_local, "h": _huella(guardada), "t": int(ahora)},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    logger.info("Login de la app de stock: %s (%s)", u, rol)
    return {
        "token": f"s1.{cuerpo}.{_firma('s1.' + cuerpo)}",
        "usuario": u,
        "rol": rol,
        "local": su_local,
    }


@router.get("/yo")
def yo(request: Request):
    """Para que la app sepa si la sesión sigue sirviendo y quién es."""
    return request.state.sesion


# Orden de las columnas de cada producto en /sa/todo (listas en vez de
# diccionarios: el pedido pesa la mitad).
COLUMNAS = [
    "id",
    "nombre",
    "material",
    "categoria",
    "medida",
    "estado",
    "color",
    "fabricante",
    "codigo",
    "cantidad",
    "precio",
    "local",
    "combo",
    "desc_pct",
    "desc_monto",
    "foto",
]

_COLS_OPCIONALES: Optional[set] = None


def _cols_productos(cur) -> set:
    global _COLS_OPCIONALES
    if _COLS_OPCIONALES is None:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='productos'"
        )
        _COLS_OPCIONALES = {r[0] for r in cur.fetchall()}
    return _COLS_OPCIONALES


def _select(cur) -> str:
    cols = _cols_productos(cur)
    desc = (
        "COALESCE(desc_contado_pct,0), COALESCE(desc_contado_monto,0)"
        if {"desc_contado_pct", "desc_contado_monto"} <= cols
        else "0, 0"
    )
    return (
        "SELECT id, nombre, COALESCE(material,''), COALESCE(categoria,''), "
        "COALESCE(medida,''), COALESCE(estado,''), COALESCE(color,''), "
        "COALESCE(fabricante,''), COALESCE(codigo,''), COALESCE(cantidad,0), "
        "COALESCE(precio_venta,0), COALESCE(local,''), COALESCE(is_combo,0), "
        f"{desc} FROM productos"
    )


def _num(v: Any):
    if v is None:
        return 0
    f = float(v)
    return int(f) if f.is_integer() else round(f, 2)


def _fila(r) -> list:
    return [
        int(r[0]),
        (r[1] or "").strip(),
        r[2] or "",
        r[3] or "",
        r[4] or "",
        r[5] or "",
        r[6] or "",
        r[7] or "",
        r[8] or "",
        int(r[9] or 0),
        _num(r[10]),
        r[11] or "",
        1 if int(r[12] or 0) == 1 else 0,
        _num(r[13]),
        _num(r[14]),
    ]


def _con_fotos(filas: List[list]) -> List[list]:
    """Agrega la foto de cada producto (la misma que usa la web).

    Si esa medida/color no tiene foto, usa la de otro producto con el mismo
    nombre (un colchón se ve igual en 1 o 2 plazas).
    """
    global _FOTO_POR_NOMBRE
    mapa = ft.mapa_fotos()
    exactas = [mapa.get(ft.clave_web(f[1], f[4], f[6]), "") for f in filas]
    por_nombre: Dict[str, str] = {}
    for f, url in zip(filas, exactas):
        if url:
            por_nombre.setdefault(f[1].strip().lower(), url)
    for f, url in zip(filas, exactas):
        f.append(url or por_nombre.get(f[1].strip().lower(), ""))
    # Se guarda para los cambios sueltos: así no hace falta otra consulta
    # (que cruza el continente) para la foto de respaldo.
    _FOTO_POR_NOMBRE = por_nombre
    return filas


# Foto de respaldo por nombre, de la última lista completa (None = todavía no).
_FOTO_POR_NOMBRE: Optional[Dict[str, str]] = None


# Locales que ya no se usan: no aparecen en la app (los datos quedan en la
# base y en la PC). Para que vuelva a aparecer, sacarlo de acá.
LOCALES_OCULTOS = {"glew"}


def _oculto(local: str) -> bool:
    """Locales que la app no muestra: los de prueba y los cerrados."""
    nombre = str(local or "").strip().lower()
    return nombre.startswith("test") or nombre in LOCALES_OCULTOS


def _filas(where: str = "", params: tuple = ()) -> List[list]:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"{_select(cur)} {where}", params)
        out = [_fila(r) for r in cur.fetchall()]
        conn.rollback()
    finally:
        put_connection(conn)
    out = [f for f in out if not _oculto(f[11])]
    if out and _FOTO_POR_NOMBRE is not None:
        # Ya está la foto de respaldo de cada nombre (de la lista completa).
        mapa = ft.mapa_fotos()
        for f in out:
            f.append(
                mapa.get(ft.clave_web(f[1], f[4], f[6]))
                or _FOTO_POR_NOMBRE.get(f[1].strip().lower(), "")
            )
    elif out:
        # Para la foto de respaldo hacen falta los otros del mismo nombre.
        nombres = list({f[1].strip().lower() for f in out})
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT DISTINCT nombre, medida, color FROM productos "
                "WHERE LOWER(TRIM(nombre)) = ANY(%s)",
                (nombres,),
            )
            mapa = ft.mapa_fotos()
            por_nombre: Dict[str, str] = {}
            for n, m, c in cur.fetchall():
                url = mapa.get(ft.clave_web(n, m, c))
                if url:
                    por_nombre.setdefault((n or "").strip().lower(), url)
            conn.rollback()
        except Exception:
            conn.rollback()
            por_nombre = {}
        finally:
            put_connection(conn)
        mapa = ft.mapa_fotos()
        for f in out:
            f.append(
                mapa.get(ft.clave_web(f[1], f[4], f[6]))
                or por_nombre.get(f[1].strip().lower(), "")
            )
    return out


def _fila_id(pid: int) -> Optional[list]:
    filas = _filas("WHERE id = %s", (pid,))
    return filas[0] if filas else None


def _filas_mismo_nombre(*nombres: str) -> List[list]:
    """Las fichas de ese producto en todos los locales (para refrescar la app)."""
    limpios = list({(n or "").strip().lower() for n in nombres if (n or "").strip()})
    if not limpios:
        return []
    return _filas("WHERE LOWER(TRIM(nombre)) = ANY(%s)", (limpios,))


def _usuario(datos: dict) -> str:
    nombre = " ".join(str(datos.get("usuario") or "").split())[:40]
    return f"{nombre} (celular)" if nombre else "celular"


def _entero(datos: dict, campo: str) -> int:
    try:
        return int(datos[campo])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, f"Falta {campo}")


def _producto(pid: int) -> list:
    fila = _fila_id(pid)
    if not fila:
        raise HTTPException(404, "Ese producto ya no existe. Actualizá la lista.")
    return fila


# ---------------------------------------------------------------------------
# LECTURA
# ---------------------------------------------------------------------------


def _ranking(cur) -> tuple:
    """Para mostrar primero lo que más se usa: en cuántas ventas salió cada
    ficha en los últimos 4 meses y cuántos movimientos de stock tuvo en 2."""
    vendidos: Dict[str, int] = {}
    movidos: Dict[str, int] = {}
    try:
        cur.execute(
            """
            SELECT d.producto_id, COUNT(DISTINCT d.venta_id)
            FROM detalle_ventas d JOIN ventas v ON v.id = d.venta_id
            WHERE v.fecha >= NOW() - INTERVAL '120 days'
              AND LOWER(COALESCE(v.estado, '')) <> 'cancelada'
              AND d.producto_id IS NOT NULL
            GROUP BY d.producto_id
            """
        )
        vendidos = {str(int(p)): int(c or 0) for p, c in cur.fetchall() if c}
    except Exception:
        logger.exception("No se pudo leer lo más vendido")
        cur.connection.rollback()
    try:
        cur.execute(
            """
            SELECT producto_id, COUNT(*) FROM historial_stock
            WHERE created_at >= NOW() - INTERVAL '60 days'
              AND accion IN ('ajuste', 'baja', 'ingreso', 'transferencia', 'venta')
              AND producto_id IS NOT NULL
            GROUP BY producto_id
            """
        )
        movidos = {str(int(p)): int(c or 0) for p, c in cur.fetchall() if c}
    except Exception:
        logger.exception("No se pudo leer lo más movido")
        cur.connection.rollback()
    return vendidos, movidos


# Lo más vendido cambia despacio: se recalcula cada 10 minutos.
_RANKING: Dict[str, Any] = {"t": 0.0, "datos": ({}, {})}
_RANKING_CADA = 600


def _armar_todo(estricto: bool = False) -> dict:
    """Todo el stock de todos los locales + cómo se arma cada combo."""
    from models import stock_model as sm

    try:
        sm.ensure_combo_schema()
    except Exception:
        pass
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"{_select(cur)} ORDER BY nombre, medida, local")
        productos = [_fila(r) for r in cur.fetchall()]
        productos = [p for p in productos if not _oculto(p[11])]
        conn.rollback()
        if time.time() - _RANKING["t"] > _RANKING_CADA:
            _RANKING["datos"] = _ranking(cur)
            _RANKING["t"] = time.time()
            conn.rollback()
        vendidos, movidos = _RANKING["datos"]
        combos: Dict[str, list] = {}
        try:
            cur.execute(
                "SELECT ci.combo_producto_id, ci.producto_id, ci.cantidad "
                "FROM combo_items ci JOIN productos p ON p.id = ci.combo_producto_id "
                "WHERE COALESCE(p.is_combo,0)=1 ORDER BY ci.combo_producto_id, ci.id"
            )
            for cid, pid, cant in cur.fetchall():
                combos.setdefault(str(int(cid)), []).append(
                    [int(pid or 0), int(cant or 0)]
                )
        except Exception:
            conn.rollback()
            if estricto:
                raise
            logger.exception("No se pudieron leer los combos")
        conn.rollback()
    finally:
        put_connection(conn)

    _con_fotos(productos)
    locales = sorted({p[11] for p in productos if p[11]})
    return {
        "columnas": COLUMNAS,
        "locales": locales,
        "productos": productos,
        "combos": combos,
        "vendidos": vendidos,
        "movidos": movidos,
        "fotos_ok": ft.puede_subir(),
        "estados": list(sm.ESTADOS),
        "medidas": list(sm.ALLOWED_MEDIDAS),
    }


def _armar_extras(estricto: bool = False) -> dict:
    """Unidades reservadas (señas, envíos, ventas de otro local) y encargos.

    Se calcula IGUAL que la columna "Disponibles" de la PC, local por local.
    """
    from models import encargos_model as em
    from models import stock_model as sm

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, COALESCE(local,'') FROM productos")
        local_de = {int(i): loc for i, loc in cur.fetchall()}
        conn.rollback()
    finally:
        put_connection(conn)
    locales = sorted({x for x in local_de.values() if x and not _oculto(x)})

    reservas: Dict[str, int] = {}
    encargos: Dict[str, dict] = {}
    fallas: List[str] = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        futuros = {loc: ex.submit(sm.get_reservas_por_producto, loc) for loc in locales}
        f_enc = ex.submit(em.get_encargos_por_producto, None)
        for loc, fut in futuros.items():
            try:
                for pid, cant in (fut.result() or {}).items():
                    # Igual que la PC: a cada local solo le cuentan sus fichas.
                    if local_de.get(int(pid)) == loc and int(cant or 0) > 0:
                        reservas[str(int(pid))] = int(cant)
            except Exception:
                logger.exception("No se pudieron leer las reservas de %s", loc)
                fallas.append(loc)
        try:
            for pid, info in (f_enc.result() or {}).items():
                encargos[str(int(pid))] = {
                    "pendiente": int(info.get("pendiente") or 0),
                    "ingresado": int(info.get("ingresado") or 0),
                    "clientes": list(info.get("clientes") or [])[:6],
                }
        except Exception:
            logger.exception("No se pudieron leer los encargos")
            fallas.append("encargos")
    if fallas and estricto:
        # Mejor seguir mostrando lo anterior que una lista a medias.
        raise RuntimeError("extras incompletos: " + ", ".join(fallas))
    return {"reservas": reservas, "encargos": encargos}


# ---------------------------------------------------------------------------
# RESPUESTAS LISTAS DE ANTEMANO
# ---------------------------------------------------------------------------
# El servidor está lejos de la base (cada consulta cruza el continente) y el
# plan gratis tiene un procesador chico: armar /todo y /extras tarda segundos.
# Por eso se tienen ARMADOS (y ya comprimidos) en memoria. Un hilo revisa
# cada pocos segundos, con UNA consulta chiquita, si algo cambió en la base
# (también lo que cambia la PC) y recién ahí los rehace. El celular manda la
# huella (ETag) de lo que ya tiene: si es la misma, no baja nada (304).

_TABLAS_VIGILADAS = [
    "productos",
    "combo_items",
    "productos_web_metadata",
    "ventas",
    "detalle_ventas",
]
_REVISAR_CADA = 8  # segundos entre revisiones
_REHACER_IGUAL = 180  # por las dudas, se rehace igual cada 3 minutos
_SIN_VIGIA_VIEJA = 60  # si el hilo no anda, a los 60 s se arma en el pedido


class _Armada:
    """Una respuesta grande, armada de antemano y comprimida."""

    def __init__(self, nombre: str, armar: Callable[..., dict]):
        self.nombre = nombre
        self.armar = armar
        self.gz: Optional[bytes] = None
        self.etag = ""
        self.hecha = 0.0
        self._lock = threading.Lock()

    def rehacer(self, si_es_de_antes: Optional[float] = None) -> None:
        with self._lock:
            if si_es_de_antes and self.gz is not None and self.hecha >= si_es_de_antes:
                return  # justo la terminó de armar el vigía
            t0 = time.time()
            datos = self.armar(estricto=self.gz is not None)
            cuerpo = json.dumps(
                datos, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            etag = '"' + hashlib.sha1(cuerpo).hexdigest()[:20] + '"'
            if etag != self.etag:
                self.gz = gzip.compress(cuerpo, 6)
                self.etag = etag
                logger.info(
                    "Lista %s rehecha en %d ms (%d KB)",
                    self.nombre,
                    (time.time() - t0) * 1000,
                    len(self.gz) // 1024,
                )
            self.hecha = time.time()

    def responder(self, request: Request) -> Response:
        _arrancar_vigia()
        vieja = time.time() - _VIGIA["vuelta"] > _SIN_VIGIA_VIEJA and (
            time.time() - self.hecha > _SIN_VIGIA_VIEJA
        )
        if self.gz is None or vieja:
            self.rehacer(si_es_de_antes=time.time())
        cab = {
            "ETag": self.etag,
            "Cache-Control": "no-cache",
            "Vary": "Accept-Encoding",
        }
        if request.headers.get("if-none-match", "") == self.etag:
            return Response(status_code=304, headers=cab)
        if "gzip" in request.headers.get("accept-encoding", "").lower():
            cab["Content-Encoding"] = "gzip"
            return Response(self.gz, media_type="application/json", headers=cab)
        return Response(
            gzip.decompress(self.gz), media_type="application/json", headers=cab
        )


_TODO = _Armada("todo", _armar_todo)
_EXTRAS = _Armada("extras", _armar_extras)
_VIGIA: Dict[str, Any] = {"hilo": None, "vuelta": 0.0}
_HAY_CAMBIO = threading.Event()
_VIGIA_LOCK = threading.Lock()


def _avisar_cambio() -> None:
    _HAY_CAMBIO.set()


def _firma_base() -> Optional[Dict[str, int]]:
    """Cuántas filas se agregaron/cambiaron/borraron en cada tabla que usa la
    app (lo lleva Postgres solo, con unos segundos de atraso). Si cambia, hay
    algo nuevo; también lo que cambia la PC directo en la base."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT relname, n_tup_ins + n_tup_upd + n_tup_del "
            "FROM pg_stat_user_tables "
            "WHERE schemaname = 'public' AND relname = ANY(%s)",
            (_TABLAS_VIGILADAS,),
        )
        firma = {str(t): int(n or 0) for t, n in cur.fetchall()}
        conn.rollback()
        return firma or None
    except Exception:
        conn.rollback()
        logger.exception("No se pudo revisar si hubo cambios")
        return None
    finally:
        put_connection(conn)


# Qué tablas mira cada lista. Las reservas se rehacen como mucho cada 20 s
# (las ventas se tocan seguido y no hace falta tanto).
_PARA_TODO = {"productos", "combo_items", "productos_web_metadata"}
_PARA_EXTRAS = {"productos", "ventas", "detalle_ventas"}
_EXTRAS_MINIMO = 20


def _vigia() -> None:
    previa: Optional[Dict[str, int]] = None
    extras_pendiente = False
    while True:
        try:
            aviso = _HAY_CAMBIO.wait(_REVISAR_CADA if previa is not None else 0)
            _HAY_CAMBIO.clear()
            firma = _firma_base()
            ahora = time.time()
            if firma is None:
                # No se pudo revisar: se rehace cada tanto, por las dudas.
                cambiadas = (
                    set(_TABLAS_VIGILADAS)
                    if previa is None or ahora - _TODO.hecha > 30
                    else set()
                )
            elif previa is None:
                cambiadas = set(_TABLAS_VIGILADAS)
            else:
                cambiadas = {
                    t for t in set(firma) | set(previa) if firma.get(t) != previa.get(t)
                }
            if "productos_web_metadata" in cambiadas:
                ft.olvidar_cache()  # subieron una foto desde la web o la PC
            if cambiadas & _PARA_EXTRAS:
                extras_pendiente = True
            hacer_todo = (
                aviso
                or bool(cambiadas & _PARA_TODO)
                or ahora - _TODO.hecha > _REHACER_IGUAL
            )
            hacer_extras = (
                aviso
                or ahora - _EXTRAS.hecha > _REHACER_IGUAL
                or (extras_pendiente and ahora - _EXTRAS.hecha > _EXTRAS_MINIMO)
            )
            for lista, hacer in ((_TODO, hacer_todo), (_EXTRAS, hacer_extras)):
                if not hacer:
                    continue
                try:
                    lista.rehacer()
                    if lista is _EXTRAS:
                        extras_pendiente = False
                except Exception:
                    logger.exception("No se pudo rehacer la lista %s", lista.nombre)
            if firma is not None:
                previa = firma
            elif previa is None:
                previa = {}
            _VIGIA["vuelta"] = time.time()
        except Exception:
            logger.exception("Falla en el vigía del stock")
            time.sleep(_REVISAR_CADA)


def _arrancar_vigia() -> None:
    hilo = _VIGIA["hilo"]
    if hilo is not None and hilo.is_alive():
        return
    with _VIGIA_LOCK:
        hilo = _VIGIA["hilo"]
        if hilo is None or not hilo.is_alive():
            hilo = threading.Thread(target=_vigia, name="vigia-stock", daemon=True)
            _VIGIA["hilo"] = hilo
            hilo.start()


def precalentar() -> None:
    """Lo llama /health (el despertador): deja la lista armándose antes de que
    algún celular la pida."""
    try:
        _arrancar_vigia()
    except Exception:
        logger.exception("No se pudo arrancar el vigía del stock")


@router.get("/todo")
def todo(request: Request):
    """Todo el stock de todos los locales + cómo se arma cada combo."""
    return _TODO.responder(request)


@router.get("/extras")
def extras(request: Request):
    """Unidades reservadas (señas, envíos, ventas de otro local) y encargos."""
    return _EXTRAS.responder(request)


def _texto(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    return str(v)


@router.get("/reservas")
def reservas(local: str):
    """Lo que está apartado en un local: señados, envíos y vendidos por otros."""
    from models import stock_model as sm

    def limpiar(filas):
        out = []
        for r in filas or []:
            out.append(
                {
                    "producto_id": int(r.get("producto_id") or 0),
                    "nombre": r.get("producto_nombre") or "",
                    "medida": r.get("producto_medida") or "",
                    "fabricante": r.get("producto_fabricante") or "",
                    "color": r.get("producto_color") or "",
                    "cantidad": int(r.get("cantidad") or 0),
                    "venta_local": r.get("venta_local") or "",
                    "fecha": _texto(
                        r.get("entrega_local_fecha") or r.get("venta_fecha")
                    ),
                }
            )
        return out

    return {
        "senas": limpiar(sm.get_reservas_senas(local)),
        "envios": limpiar(sm.get_reservas_envios(local)),
        "otros": limpiar(sm.get_reservas_interlocal(local)),
    }


def _historial_sql(where: str, params: tuple, limite: int) -> List[dict]:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT h.id, h.producto_id, h.accion, COALESCE(h.detalle,''),
                   h.cantidad, COALESCE(h.usuario,''), COALESCE(h.local,''),
                   h.created_at, COALESCE(h.motivo,''), COALESCE(h.undone,0),
                   COALESCE(p.nombre,''), COALESCE(p.medida,''), h.meta
              FROM historial_stock h
              LEFT JOIN productos p ON p.id = h.producto_id
             WHERE {where}
             ORDER BY h.created_at DESC, h.id DESC
             LIMIT %s
            """,
            params + (limite,),
        )
        filas = cur.fetchall()
        conn.rollback()
    finally:
        put_connection(conn)
    out = []
    for r in filas:
        out.append(
            {
                "id": int(r[0]),
                "producto_id": int(r[1] or 0),
                "accion": r[2] or "",
                "detalle": r[3],
                "cantidad": None if r[4] is None else int(r[4]),
                "usuario": r[5],
                "local": r[6],
                "fecha": _texto(r[7]),
                "motivo": r[8],
                "deshecho": int(r[9] or 0) == 1,
                "nombre": r[10],
                "medida": r[11],
                "meta": r[12] if isinstance(r[12], str) else "",
            }
        )
    return out


@router.get("/historial")
def historial(ids: str, limite: int = 60):
    """Movimientos de un producto (todas sus fichas, en todos los locales)."""
    try:
        lista = [int(x) for x in ids.split(",") if x.strip()][:20]
    except ValueError:
        raise HTTPException(400, "ids inválidos")
    if not lista:
        return []
    return _historial_sql("h.producto_id = ANY(%s)", (lista,), min(limite, 200))


@router.get("/actividad")
def actividad(dias: int = 3, limite: int = 150):
    """Lo último que se movió en el stock, de todos los locales."""
    from datetime import datetime, timedelta

    desde = (datetime.now() - timedelta(days=max(1, min(dias, 31)))).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    return _historial_sql("h.created_at >= %s", (desde,), min(limite, 400))


# ---------------------------------------------------------------------------
# CAMBIOS
# ---------------------------------------------------------------------------


@router_admin.post("/cantidad")
def cambiar_cantidad(datos: dict):
    """Deja la cantidad en ``ahora`` si en la base sigue habiendo ``antes``.

    Si mientras tanto se vendió o se movió algo (otra PC, otro celular), NO
    se pisa: se avisa con la cantidad actual (error 409).
    """
    from models import stock_queue_api as qa

    pid = _entero(datos, "id")
    antes = _entero(datos, "antes")
    ahora = _entero(datos, "ahora")
    if ahora < 0:
        raise HTTPException(400, "La cantidad no puede ser negativa")
    fila = _producto(pid)
    if fila[12] == 1:
        raise HTTPException(
            400, "Los combos no tienen stock propio: se arman con sus piezas"
        )
    if ahora == antes and fila[9] == antes:
        return {"ok": True, "productos": [fila]}

    delta = ahora - antes
    ok, msg = qa.execute_increment(
        {
            "producto_id": pid,
            "delta": delta,
            "cantidad_esperada": antes,
            "usuario": _usuario(datos),
            "local": fila[11],
            "detalle": "celular " + (f"+{delta}" if delta > 0 else str(delta)),
            "motivo": str(datos.get("motivo") or "")[:200],
        }
    )
    if not ok:
        actual = _fila_id(pid)
        if actual and actual[9] != antes:
            raise HTTPException(
                409,
                {
                    "mensaje": (
                        f"Mientras lo cambiabas, alguien lo movió: en {actual[11]} "
                        f"ahora hay {actual[9]}. No se guardó tu cambio."
                    ),
                    "productos": [actual],
                },
            )
        raise HTTPException(400, msg)
    return {"ok": True, "mensaje": msg, "productos": [_producto(pid)]}


@router_admin.post("/transferir")
def transferir(datos: dict):
    """Pasa unidades de un local a otro (la misma transferencia de la PC)."""
    from models import stock_queue_api as qa

    pid = _entero(datos, "id")
    cantidad = _entero(datos, "cantidad")
    destino = str(datos.get("destino") or "").strip()
    if cantidad <= 0:
        raise HTTPException(400, "Elegí cuántas pasar")
    if not destino:
        raise HTTPException(400, "Elegí a qué local")
    fila = _producto(pid)
    if fila[12] == 1:
        raise HTTPException(400, "Los combos no se transfieren: pasá sus piezas")
    ok, msg = qa.execute_transfer(
        {
            "producto_id": pid,
            "cantidad": cantidad,
            "from_local": fila[11],
            "to_local": destino,
            "usuario": _usuario(datos),
        }
    )
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "mensaje": msg, "productos": _filas_mismo_nombre(fila[1])}


_CAMPOS = {
    "nombre",
    "material",
    "categoria",
    "medida",
    "color",
    "fabricante",
    "codigo",
    "precio_venta",
}


_INDICE_CAMPO = {
    "nombre": 1,
    "material": 2,
    "categoria": 3,
    "medida": 4,
    "color": 6,
    "fabricante": 7,
    "codigo": 8,
    "precio_venta": 10,
}


def _mismo_valor(fila: list, campo: str, valor) -> bool:
    actual = fila[_INDICE_CAMPO[campo]]
    if campo == "precio_venta":
        return float(actual or 0) == float(valor or 0)
    return str(actual or "").strip().lower() == str(valor or "").strip().lower()


def _filas_ids(ids: List[int]) -> List[list]:
    if not ids:
        return []
    return _filas("WHERE id = ANY(%s)", (list(ids),))


def _juntar(*listas: List[list]) -> List[list]:
    vistos, out = set(), []
    for lista in listas:
        for f in lista:
            if f[0] not in vistos:
                vistos.add(f[0])
                out.append(f)
    return out


@router_admin.post("/campo")
def cambiar_campo(datos: dict):
    """Cambia un dato (nombre, medida, color, ...) en todas las fichas del
    producto (``ids``: una por local), igual que la vista "Todos los locales"
    de la PC. Sin ``ids``, solo en la ficha indicada (más sus equivalentes,
    como una celda de la PC)."""
    from models import stock_queue_api as qa

    pid = _entero(datos, "id")
    campo = str(datos.get("campo") or "")
    if campo not in _CAMPOS:
        raise HTTPException(400, "Ese dato no se puede cambiar desde acá")
    try:
        otros = [int(x) for x in (datos.get("ids") or []) if int(x) != pid][:20]
    except (TypeError, ValueError):
        raise HTTPException(400, "ids inválidos")
    valor = datos.get("valor")
    if campo == "precio_venta":
        try:
            valor = int(round(float(valor)))
        except (TypeError, ValueError):
            raise HTTPException(400, "Precio inválido")
        if valor <= 0:
            raise HTTPException(400, "El precio tiene que ser mayor a cero")
    else:
        valor = " ".join(str(valor or "").split())
        if campo in ("nombre", "categoria") and not valor:
            raise HTTPException(400, f"El {campo} no puede quedar vacío")
        if campo == "material":
            valor = valor.lower()
    fila = _producto(pid)
    if fila[12] == 1 and campo != "precio_venta":
        raise HTTPException(400, "Los datos del combo se cambian desde Editar combo")

    def aplicar(f: list):
        return qa.execute_update_field(
            {
                "producto_id": f[0],
                "field": campo,
                "value": valor,
                "usuario": _usuario(datos),
                "local": f[11],
                "motivo": "edición desde el celular",
            }
        )

    ok, msg = aplicar(fila)
    if not ok:
        raise HTTPException(400, msg)
    avisos = []
    for oid in otros:
        f = _fila_id(oid)
        # Puede que ya lo haya copiado la PC sola (nombre, medida, precio...)
        if not f or _mismo_valor(f, campo, valor):
            continue
        ok_o, msg_o = aplicar(f)
        if not ok_o:
            avisos.append(f"{f[11]}: {msg_o}")
    if campo in ("nombre", "medida", "color"):
        # La foto de la web va atada a nombre + medida + color: que la siga.
        nueva = list(fila)
        nueva[{"nombre": 1, "medida": 4, "color": 6}[campo]] = valor
        ft.seguir_foto(
            ft.clave_web(fila[1], fila[4], fila[6]),
            ft.clave_web(nueva[1], nueva[4], nueva[6]),
        )
    nuevo_nombre = valor if campo == "nombre" else fila[1]
    return {
        "ok": True,
        "mensaje": msg,
        "avisos": avisos,
        "productos": _juntar(
            _filas_ids([pid] + otros), _filas_mismo_nombre(fila[1], nuevo_nombre)
        ),
    }


@router_admin.post("/contado")
def descuento_contado(datos: dict):
    """Prende o apaga el 10% de descuento en efectivo (todos los locales)."""
    from models import descuento_contado as dc

    pid = _entero(datos, "id")
    activo = bool(datos.get("activo"))
    fila = _producto(pid)
    monto = float(fila[14] or 0)
    try:
        dc.set_marca(pid, activo, monto=monto)
    except Exception as e:
        raise HTTPException(400, f"No se pudo guardar el descuento: {e}")
    return {"ok": True, "productos": _filas_mismo_nombre(fila[1])}


@router_admin.post("/estado")
def cambiar_estado(datos: dict):
    """Pasa unidades a otro estado (ej. 'En promoción'), con precio opcional."""
    from models import stock_model as sm

    pid = _entero(datos, "id")
    cantidad = _entero(datos, "cantidad")
    estado = str(datos.get("estado") or "").strip()
    motivo = str(datos.get("motivo") or "").strip()
    precio = datos.get("precio")
    fila = _producto(pid)
    if estado not in sm.ESTADOS:
        raise HTTPException(400, "Estado inválido")
    if cantidad <= 0 or cantidad > fila[9]:
        raise HTTPException(400, f"Elegí entre 1 y {fila[9]} unidades")
    if estado.lower() == (fila[5] or "").lower() and not precio:
        raise HTTPException(400, "Ya está en ese estado")
    if estado.lower() == "reacondicionado" and not motivo:
        raise HTTPException(400, "Para Reacondicionado poné el motivo")
    try:
        precio = int(precio) if precio else None
    except (TypeError, ValueError):
        raise HTTPException(400, "Precio inválido")
    ok, msg = sm.change_state_quantity(
        producto_id=pid,
        cantidad=cantidad,
        nuevo_estado=estado,
        nuevo_precio=precio,
        usuario=_usuario(datos),
        local=fila[11],
        motivo=motivo,
    )
    if not ok:
        raise HTTPException(400, msg)
    try:
        sm.merge_duplicate_products(fila[11])
    except Exception:
        logger.exception("No se pudieron unir repetidos tras cambiar estado")
    return {"ok": True, "mensaje": msg, "productos": _filas_mismo_nombre(fila[1])}


@router_admin.post("/nuevo")
def producto_nuevo(datos: dict):
    """Da de alta un producto (queda en todos los locales, con su cantidad
    solo en el local elegido), igual que el formulario de la PC."""
    from models import stock_queue_api as qa

    nombre = " ".join(str(datos.get("nombre") or "").split())
    categoria = " ".join(str(datos.get("categoria") or "").split())
    local = str(datos.get("local") or "").strip()
    if not nombre or not categoria or not local:
        raise HTTPException(400, "Faltan nombre, categoría o local")
    try:
        precio = int(round(float(datos.get("precio") or 0)))
        cantidad = int(datos.get("cantidad") or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, "Precio o cantidad inválidos")
    if precio <= 0:
        raise HTTPException(400, "Poné el precio")
    if cantidad < 0:
        raise HTTPException(400, "La cantidad no puede ser negativa")
    ok, msg = qa.execute_add_product(
        {
            "nombre": nombre,
            "material": str(datos.get("material") or "").strip(),
            "categoria": categoria,
            "medida": str(datos.get("medida") or "").strip() or None,
            "codigo": str(datos.get("codigo") or "").strip() or None,
            "estado": str(datos.get("estado") or "Nuevo").strip() or "Nuevo",
            "color": str(datos.get("color") or "").strip() or None,
            "fabricante": str(datos.get("fabricante") or "").strip(),
            "precio_costo": 0,
            "precio_venta": precio,
            "cantidad": cantidad,
            "local": local,
            "usuario": _usuario(datos),
            "force_update": False,
        }
    )
    if not ok:
        if "ya existe" in (msg or "").lower():
            raise HTTPException(
                400, "Ese producto ya existe en ese local. Buscalo y sumale."
            )
        raise HTTPException(400, msg)
    return {"ok": True, "mensaje": msg, "productos": _filas_mismo_nombre(nombre)}


@router_admin.post("/eliminar")
def eliminar(datos: dict):
    """Borra el producto en los locales indicados (normalmente todos)."""
    from models import stock_model as sm
    from models import stock_queue_api as qa

    try:
        ids = [int(x) for x in (datos.get("ids") or [])][:20]
    except (TypeError, ValueError):
        raise HTTPException(400, "ids inválidos")
    if not ids:
        raise HTTPException(400, "No hay nada para borrar")
    usuario = _usuario(datos)
    borrados, errores = [], []
    for pid in ids:
        fila = _fila_id(pid)
        if not fila:
            borrados.append(pid)
            continue
        if fila[12] == 1:
            ok, msg = sm.delete_combo(pid, fila[11], usuario=usuario)
        else:
            ok, msg = qa.execute_delete_product(
                {"producto_id": pid, "local": fila[11], "usuario": usuario}
            )
        if ok:
            borrados.append(pid)
        else:
            errores.append(f"{fila[11]}: {msg}")
    if errores and not borrados:
        raise HTTPException(400, "; ".join(errores))
    return {"ok": True, "borrados": borrados, "errores": errores}


@router_admin.post("/deshacer")
def deshacer(datos: dict):
    """Deshace un movimiento del historial (hasta 24 horas, como en la PC)."""
    from models import stock_model as sm

    hid = _entero(datos, "id")
    quien = _usuario(datos)
    ok, msg = sm.undo_historial_entry(hid, quien)
    if not ok and "administrador" in (msg or "").lower():
        # La app la usan solo los jefes (administradores): la PC pide ser admin
        # para deshacer más de 20 unidades, así que se hace como el admin y
        # queda anotado quién fue desde el celular.
        admin = _usuario_admin()
        if admin:
            ok, msg = sm.undo_historial_entry(hid, admin)
            if ok:
                _anotar_deshecho_por(hid, quien)
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "mensaje": msg}


def _usuario_admin() -> Optional[str]:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT username FROM usuarios WHERE LOWER(role)='admin' ORDER BY id LIMIT 1"
        )
        r = cur.fetchone()
        conn.rollback()
        return r[0] if r else None
    except Exception:
        conn.rollback()
        return None
    finally:
        put_connection(conn)


def _anotar_deshecho_por(hid: int, quien: str) -> None:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("UPDATE historial_stock SET undone_by=%s WHERE id=%s", (quien, hid))
        conn.commit()
    except Exception:
        conn.rollback()
    finally:
        put_connection(conn)


@router_admin.post("/unir-repetidos")
def unir_repetidos(datos: dict):
    """Junta fichas repetidas (mismo producto cargado dos veces en un local)."""
    from models import stock_model as sm

    local = str(datos.get("local") or "").strip()
    if local:
        locales = [local]
    else:
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT DISTINCT local FROM productos WHERE local <> ''")
            locales = [r[0] for r in cur.fetchall() if not _oculto(r[0])]
            conn.rollback()
        finally:
            put_connection(conn)
    total = 0
    for loc in locales:
        try:
            total += int(sm.merge_duplicate_products(loc) or 0)
        except Exception:
            logger.exception("No se pudieron unir repetidos en %s", loc)
    return {"ok": True, "unidos": total}


def _items_combo(datos: dict) -> List[dict]:
    items = []
    for it in datos.get("items") or []:
        try:
            pid = int(it.get("producto_id"))
            cant = int(it.get("cantidad") or 1)
        except (TypeError, ValueError, AttributeError):
            continue
        if pid > 0 and cant > 0:
            items.append({"producto_id": pid, "cantidad": cant})
    if len(items) < 2:
        raise HTTPException(400, "Un combo lleva al menos 2 productos")
    return items


def _datos_combo(datos: dict) -> dict:
    nombre = " ".join(str(datos.get("nombre") or "").split())
    if not nombre:
        raise HTTPException(400, "Poné el nombre del combo")
    try:
        precio = float(datos.get("precio") or 0)
    except (TypeError, ValueError):
        precio = 0
    if precio <= 0:
        raise HTTPException(400, "Poné el precio del combo")
    return {"nombre": nombre, "precio": precio}


@router_admin.post("/combos")
def crear_combo(datos: dict):
    from models import stock_model as sm

    base = _datos_combo(datos)
    local = str(datos.get("local") or "").strip()
    if not local:
        raise HTTPException(400, "Elegí el local")
    ok, msg, _ = sm.create_combo(
        local,
        base["nombre"],
        base["precio"],
        _items_combo(datos),
        usuario=_usuario(datos),
        categoria=str(datos.get("categoria") or "").strip() or "combo",
    )
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "mensaje": msg}


@router_admin.put("/combos/{combo_id}")
def editar_combo(combo_id: int, datos: dict):
    from models import stock_model as sm

    fila = _producto(combo_id)
    if fila[12] != 1:
        raise HTTPException(400, "Eso no es un combo")
    base = _datos_combo(datos)
    ok, msg = sm.update_combo(
        combo_id,
        fila[11],
        base["nombre"],
        base["precio"],
        _items_combo(datos),
        usuario=_usuario(datos),
        categoria=fila[3] or "combo",
        medida=fila[4],
        estado=fila[5],
        color=fila[6],
        fabricante=fila[7],
        material=fila[2],
        codigo=fila[8],
    )
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "mensaje": msg}


# ---------------------------------------------------------------------------
# ACTUALIZACIÓN DE LA APP (separada de la del jefe)
# ---------------------------------------------------------------------------


@router_admin.post("/foto")
async def subir_foto(
    id: int = Form(...), usuario: str = Form(""), archivo: UploadFile = File(...)
):
    """Foto nueva para el producto (queda también en la página web)."""
    fila = _producto(id)
    contenido = await archivo.read()
    url = ft.guardar_foto(id, contenido, archivo.content_type)
    logger.info("Foto nueva de %s por %s", fila[1], _usuario({"usuario": usuario}))
    return {"ok": True, "url": url, "productos": _filas_mismo_nombre(fila[1])}


@router_libre.get("/version")
def version():
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT to_regclass('public.movil_version_stock')")
        if cur.fetchone()[0] is None:
            return {"hay_version": False}
        cur.execute(
            "SELECT version_codigo, version_nombre, url, notas, obligatoria "
            "FROM movil_version_stock ORDER BY version_codigo DESC LIMIT 1"
        )
        fila = cur.fetchone()
        conn.rollback()
    finally:
        put_connection(conn)
    if not fila:
        return {"hay_version": False}
    return {
        "hay_version": True,
        "version_codigo": fila[0],
        "version_nombre": fila[1],
        "url": fila[2],
        "notas": fila[3] or "",
        "obligatoria": bool(fila[4]),
    }


# ---------------------------------------------------------------------------
# BOLETAS DEL CELULAR (se arman en el local y se imprimen en su PC)
# ---------------------------------------------------------------------------


def _local_real(nombre: str) -> str:
    """El local tal como está escrito en los productos ('estacion' -> 'Estación')."""
    from models import boletas_celular as bc

    buscado = bc.clave_local(nombre)
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT DISTINCT COALESCE(local,'') FROM productos")
        for (loc,) in cur.fetchall():
            if loc and bc.clave_local(loc) == buscado and not _oculto(loc):
                conn.rollback()
                return loc
        conn.rollback()
    finally:
        put_connection(conn)
    raise HTTPException(400, "Ese local no existe.")


@router.post("/boletas")
def boleta_nueva(request: Request, datos: dict):
    """Guarda la boleta para que la abra la PC del local.

    Un usuario de local la manda SIEMPRE a su local; un administrador elige
    a qué local mandarla."""
    from models import boletas_celular as bc

    sesion = request.state.sesion
    if sesion["rol"] == "admin":
        local = _local_real(str(datos.get("local") or ""))
    else:
        local = sesion["local"]
    quien = sesion["usuario"] or " ".join(str(datos.get("usuario") or "").split())[:40]
    try:
        boleta = bc.crear(
            local,
            quien,
            datos.get("items") or [],
            datos.get("cliente") or {},
            str(datos.get("nota") or ""),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(409, str(e))
    logger.info(
        "Boleta del celular #%s para %s (%s productos) por %s",
        boleta["id"],
        local,
        len(boleta["items"]),
        quien,
    )
    return {"ok": True, "boleta": boleta}


@router.get("/boletas")
def boletas(request: Request, local: str = ""):
    """Las boletas de las últimas semanas: las de mi local (o, si soy
    administrador, las del local que pida o de todos)."""
    from models import boletas_celular as bc

    sesion = request.state.sesion
    if sesion["rol"] == "admin":
        return bc.del_local(local or None)
    return bc.del_local(sesion["local"])


@router.post("/boletas/{bid}/anular")
def boleta_anular(request: Request, bid: int):
    from models import boletas_celular as bc

    sesion = request.state.sesion
    solo_de = None if sesion["rol"] == "admin" else sesion["local"]
    hecha = bc.anular(bid, (sesion["usuario"] or "celular") + " (celular)", solo_de)
    if hecha is None:
        actual = bc.una(bid)
        if actual and actual["estado"] == "emitida":
            raise HTTPException(
                409, "Esa boleta ya se cobró en la compu: no se puede borrar."
            )
        raise HTTPException(404, "No se encontró esa boleta.")
    return {"ok": True, "boleta": hecha}
