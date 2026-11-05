# Red privada con Tailscale

El Core escucha solo en `127.0.0.1` por defecto. Para sincronizar desde Android
o alcanzar la UI desde otro equipo, usa Tailscale en los dos extremos, en la
misma tailnet. HTTP circula dentro del túnel cifrado de Tailscale; no publiques
el Core, su puerto ni el LLM en internet y no configures redirección de puertos.
El token sigue siendo necesario y debe tratarse como secreto.

## Conectar los dispositivos

1. Instala Tailscale en el equipo del Core siguiendo la [guía oficial para Linux](https://tailscale.com/docs/install/linux)
   y en Android desde la [guía de instalación](https://tailscale.com/docs/install).
   En Linux ejecuta `sudo tailscale up`, autentica el equipo y comprueba:

   ```bash
   tailscale status
   tailscale ip -4
   ```

2. Copia la IP IPv4 de Tailscale del Core, por ejemplo `100.x.y.z`. Repite el
   instalador con las mismas rutas y opciones, sustituyendo la IP real:

   ```bash
   ./deploy/install.sh --with-worker --host 100.x.y.z
   ```

   Reinicia el Core si lo ejecutas a mano. Si una configuración anterior del
   Worker apuntaba a loopback, comprueba `CORE_URL` en `worker.env`; el script
   conserva esa opción al reinstalar. Al enlazar solo a la IP de Tailscale, la
   UI ya no responderá en `127.0.0.1`: utiliza esa IP también en el navegador.
   En el arranque la IP debe existir; inicia Tailscale antes del Core. No uses
   `0.0.0.0` en el host como atajo, pues escucha en todas las interfaces.
3. En Android, conecta Tailscale, abre los ajustes de Flashback e introduce la
   URL absoluta `http://100.x.y.z:8000` y un token `review` independiente
   (creado como se indica en [INSTALL.md](INSTALL.md)). Sin puerto explícito en
   la URL se usaría el puerto HTTP predeterminado, no el 8000 de Flashback.

Con [MagicDNS](https://tailscale.com/docs/features/magicdns) activado también
puedes usar el nombre de la máquina de la tailnet en la URL. La app admite HTTP
(cleartext) para esta VPN y avisa si el destino no es privado, loopback, `.local`
o del rango `100.64.0.0/10`; el aviso no bloquea la conexión. Un nombre MagicDNS
puede activar el aviso aunque resuelva dentro de la tailnet: usa la IP o verifica
el destino y la conexión VPN. Fuera de la VPN, HTTP no cifra el token ni los datos.

## Acceso mínimo

Revisa la política de la tailnet: las reglas amplias existentes también pueden
conceder acceso. En [controles de acceso](https://tailscale.com/docs/features/access-control)
y [etiquetas](https://tailscale.com/docs/features/tags) se explica cómo definir
propietarios y asignar etiquetas. Como criterio, etiqueta el servidor
`tag:flashback-core` y permite solo TCP 8000 desde la identidad o dispositivos
que usan la app, el navegador y el Worker. Si el Worker es un equipo dedicado,
puede tener una etiqueta propia; el móvil de usuario puede seleccionarse por
identidad. Comprueba las reglas con las herramientas de prueba de la política y
elimina permisos más amplios que anulen la restricción. No abras el puerto del
LLM: solo el Worker local lo necesita. Los roles de Flashback siguen limitando
las operaciones incluso entre dispositivos autorizados por la VPN.

## Topologías y apagado

En la topología A, Core, embeddings, Worker y LLM viven en el PC; Android
sincroniza cuando ese PC está encendido y conectado. Si se apaga, la app permite
repasar la réplica ya descargada, conserva respuestas y marcas pendientes y las
sincroniza después; no ve cambios nuevos ni puede administrar el contenido. La
cola queda guardada, pero no hay generación hasta que vuelvan Core y Worker.

En la topología B, el Core y su servidor de embeddings están en una máquina
siempre encendida y el Worker y el LLM permanecen en el PC con GPU. Configura en
el Worker remoto `CORE_URL=http://100.x.y.z:8000` con la IP del Core, un token
`worker` de ese Core y su propio YAML con la URL local del LLM. Ambos equipos
necesitan Tailscale y una regla que permita al Worker llegar al Core; el LLM
sigue en loopback del PC. Con el PC apagado, el Core disponible puede sincronizar
con Android y mostrar su UI y cola, pero no ejecutar trabajos de LLM. El traslado
requiere preservar `DATA_DIR`, credenciales y copias; consulta [BACKUP.md](BACKUP.md).
