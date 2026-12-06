# Loky Control Simulator

Mando virtual por móvil (acelerador, freno, volante, botones) para Farming Simulator 25, controlado por WiFi local. Beta gratuita.

- `app/` — el programa de la PC (Python) y las páginas del móvil y del panel de configuración.
- `packaging/` — scripts para generar `LokyControl.exe` y su instalador de Windows con Inno Setup.
- `site/` — la página web del proyecto (GitHub Pages), que muestra siempre la última versión publicada en [Releases](../../releases).
- `.github/workflows/build-windows.yml` — al subir una etiqueta `vX.Y.Z`, compila el `.exe`, crea el instalador y lo publica solo en Releases.

## Publicar una versión nueva

1. Cambia `version` en `app/app-meta.json`.
2. `git tag vX.Y.Z && git push origin vX.Y.Z`
3. Espera a que termine la acción en la pestaña **Actions** del repositorio (unos 5-10 minutos).
4. El instalador aparece en **Releases** y la web lo detecta sola.

No afiliado a GIANTS Software. "Farming Simulator" es marca de GIANTS Software.
