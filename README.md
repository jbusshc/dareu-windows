# dareu-windows

Batería, efectos RGB y brillo de teclados **Dareu** desde un icono junto al reloj de
Windows, por el receptor 2.4G. Incluye también un comando.

*Windows tray app (battery, RGB effects, brightness) and CLI for Dareu keyboards over the 2.4G receiver.*

Es la versión para Windows de [dareu-linux](https://github.com/jbusshc/dareu-linux), donde
está documentado el protocolo. No instala ningún driver ni necesita permisos de administrador.

## Compatibilidad

| Teclado | Conexión | Estado |
|---|---|---|
| Dareu FLEX 75 (`TK53N`, pid `0202`) | Receptor 2.4G `260d:0042` | Batería, efectos y brillo probados en Windows 11 |
| Dareu FLEX 75 | Cable USB | Sin probar |
| Dareu EK75 / EK75 Pro | Receptor o cable | Sin probar |

## Uso

Requiere [Python](https://www.python.org/downloads/) 3.10 o posterior, sin dependencias.

**Icono:** doble clic en `dareu_bandeja.pyw`. El número es el porcentaje de batería:

- fondo verde: cargando; rojo: 20 % o menos; gris: teclado dormido o apagado (última lectura).
- Avisa una vez al llegar al 20 %. Lee el teclado cada minuto (cada 5 s con el cable), al pasar el ratón
  por encima y al enchufar o quitar un dispositivo USB.
- Con un clic se abre el menú: efecto, color, velocidad, brillo, actualizar,
  **Iniciar con Windows** y salir. Si la luz está apagada, elegir un efecto o un color
  la enciende al 60 %.

El porcentaje es el que informa el teclado y es aproximado: al enchufar el cable puede
saltar varios puntos (en el FLEX 75, de 81 a 89 % en segundos).

Si no lo ves, está en la flecha `^` junto al reloj; arrástralo a la barra para dejarlo fijo.

**Comando:**

```powershell
python dareu.py                 # batería, efecto y brillo
python dareu.py estado --json
python dareu.py color ff8000
python dareu.py brillo 60
```

Los cambios de nivel quedan en `%LOCALAPPDATA%\dareu\bateria.csv`.
Pruebas, sin teclado: `python -m unittest`.

## Detalle de Windows

Windows separa cada interfaz USB en colecciones. El canal de control del receptor (feature
report de 64 bytes, usage page `0xFF00`) queda dentro de la colección de control multimedia
de `MI_03`, así que se busca por ese report y no por la usage page de la colección.

**No enviar 3/4 (color por tecla)**: en el EK75 cuelga el receptor. `dareu.py` lo bloquea.

## Desinstalar

Desmarca **Iniciar con Windows**, pulsa **Salir** y borra la carpeta.

## Licencia

[MIT](LICENSE). Proyecto no oficial, sin relación con Dareu. Úsalo bajo tu responsabilidad.
Créditos de la ingeniería inversa en [dareu-linux](https://github.com/jbusshc/dareu-linux#créditos-y-licencia).
