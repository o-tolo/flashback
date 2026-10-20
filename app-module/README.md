# Bitácora Mobile

PWA de repaso en español, instalable y con catálogo IndexedDB. Descarga preguntas
del Core, permite estudiar sin conexión y conserva cada respuesta hasta recibir
su confirmación y conciliar los cambios. El Core conserva toda la lógica FSRS.
El worker GPU no interviene en el repaso.

## Arranque

Requiere Node >=22.12; entorno verificado: Node 22.19.0 y npm 10.9.3.

```sh
cd app-module
npm ci
cp .env.example .env
npm run dev
```

El proxy de desarrollo reenvía `/api` a `http://127.0.0.1:8000`. Ajusta
`CORE_PROXY_TARGET` en `.env` para otro Core. Abre el origen del frontend y conecta
con `/api` y tu token **review**. Ningún token debe ir en `.env` ni en variables
`VITE_*`. La instalación real desde Android requiere HTTPS confiable.

```sh
npm run check
npm run test:e2e
npm run test:core
npm run test:e2e:core
npm run build
npm run preview
```

Compila antes de ejecutar E2E: las pruebas usan `dist`, Service Worker real,
Chromium y un servidor HTTP de fixtures en puertos 4173/4174. La prueba contra
Core real usa una instalación Python y un `DATA_DIR` temporal independiente.
Consulta los requisitos y comandos completos en [TESTING.md](docs/TESTING.md).

## Documentación

- [Arquitectura y persistencia](docs/ARCHITECTURE.md)
- [Contrato e integración con Core](docs/CORE_INTEGRATION.md)
- [Despliegue HTTPS, proxy e instalación](docs/DEPLOYMENT.md)
- [Pruebas, resultados y límites verificados](docs/TESTING.md)
- [Guía de uso y recuperación](docs/USER_GUIDE.md)

Los pendientes no son un respaldo del Core: antes del ACK solo existen en este
navegador. Exporta su JSON en Sincronización. El navegador puede eliminar datos
locales; solicitar almacenamiento persistente reduce ese riesgo, sin garantizarlo.
