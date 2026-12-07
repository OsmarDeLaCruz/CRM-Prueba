# CRM nativos de IA y open source controlables por agentes (estado a octubre 2026)

Nota de método: 9 búsquedas y 3 lecturas completas. Muchas fuentes son agregadores o blogs de competidores (folk.app, Truto); se marca cuando la cifra no se pudo contrastar con fuente primaria. No se encontró en ninguna fuente una afirmación explícita de "paridad total UI = agente".

## 1. Quién construye CRM operado por agentes y qué ofrece (alcance del control)

### Takeaway
El segmento existe y está financiado (Lightfield, Day AI, Reevo, Attio, Rox), pero casi todos son CRM de ventas en inglés para EE. UU. con chat/MCP encima; solo crmkit es "agent-first" de verdad (sin UI) y es un proyecto minúsculo. Ningún hallazgo cubre CRM+ERP (inventario, facturación) con paridad total UI-agente.

### Cited Findings
- Un agregador reporta 23 empresas de CRM/revenue-OS nativas de IA con más de 515 M USD de financiamiento divulgado a junio 2026 (cifra de agregador, no verificada) — [Extruct](https://extruct.ai/data-room/ai-native-crm)
- Attio: Serie B de 52 M USD en agosto 2025 liderada por GV, 5,000 clientes de pago (según blog de competidor); otros trackers hablan de hasta 141 M USD totales, sin confirmar — [Truto](https://www.truto.one/blog/best-mcp-server-for-attio-in-2026)
- Attio tiene servidor MCP alojado propio (OAuth; Claude, ChatGPT, Cursor); lecturas auto-aprobadas, escrituras piden confirmación; incluido en los cuatro planes, incluido el gratuito. "Ask Attio" es un agente interno distinto, orientado a análisis/Q&A — [Truto](https://www.truto.one/blog/best-mcp-server-for-attio-in-2026), [folk.app](https://www.folk.app/ja/articles/attio-mcp) (competidor)
- Lightfield (de los fundadores de Tome): Serie A de 47 M USD liderada por a16z, 9 sep 2026; coinversores Maverick, Coatue, Greylock, Lightspeed; lanzó en nov 2025; más de 5,000 empresas registradas (autorreportado); valuación ~121 M USD por análisis de mercado secundario (no oficial) — [Dealroom](https://dealroom.co/news/149823-ai-crm-startup-lightfield-raises-47m-series-a-led-by-a16z/), [Unite.ai](https://unite.ai/lightfield-raises-47m-series-a-led-by-a16z-to-accelerate-growth/)
- Lightfield producto: sin esquema previo, ingiere correos/reuniones/Slack, agentes redactan y envían outreach, actualizan etapas en bloque, constructor de workflows con pasos de agente, webhooks y HTTP; "MCP connectors" mencionado sin detalle. Precios: gratis; Startup 36 USD/usuario/mes (10,000 registros); Pro 99 USD/usuario/mes (50K registros). Objetivo: startups con VC de 1 a 50 empleados — [SaaStr](https://www.saastr.com/saastr-ai-app-of-the-week-lightfield-the-ai-native-crm-that-killed-tomes-25-million-users-to-build-something-better/)
- Day AI: Serie A de 20 M USD liderada por Sequoia (feb 2026) sobre semilla de 4 M; fundadores ex-HubSpot (Christopher O'Donnell, Michael Pici); plataforma "CRMx" con "context graph"; GA tras ~120 clientes en prueba privada; se posiciona como reemplazo de CRM para startups o capa complementaria. La fuente no menciona MCP ni API — [Pulse 2.0](https://pulse2.com/day-ai-20-million-series-a/)
- Reevo: debutó nov 2025 con 80 M USD (Khosla y Kleiner Perkins; la fuente discrepa si es semilla o Serie A); plataforma GTM (marketing, ventas, éxito del cliente) con marcador, secuenciador, inteligencia de reuniones y "GTM Co-Pilot"; en feb 2026 dijo que la demanda se multiplicó 4x. Sin evidencia de MCP encontrada — [Business Wire](https://businesswire.com/news/home/20251105759977/en/Reevo-Debuts-with-$80-Million-in-Funding-as-the-Only-AI-Native-GTM-Platform-Spanning-Marketing-Sales-and-Customer-Success), [Pulse 2.0](https://pulse2.com/reevo-80-million-closed-to-launch-ai-native-go-to-market-platform-unifying-marketing-sales-and-customer-success/)
- Rox: un reporte (con fuentes anónimas, no anuncio oficial) dice que levantó a valuación de 1.2 B USD con General Catalyst; 50 M USD divulgados en nov 2024 — [Dealroom/búsqueda](https://dealroom.co/news/149823-ai-crm-startup-lightfield-raises-47m-series-a-led-by-a16z/) (mención secundaria, baja confianza)
- Clarify y Monaco: solo comparativas de competidor (folk.app): Clarify = CRM centrado en IA que reúne contexto de conversaciones y sugiere pasos; Monaco = enfoque "AI-native" que automatiza outbound. No se halló financiamiento de ninguno — [folk.app](https://www.folk.app/ko/articles/clarify-vs-monaco-crm-crm-startup)
- Fixture (YC W26): CRM nativo de IA para startups, usable desde Claude; 500K USD semilla ene 2026; el directorio no detecta superficie de agente pública ni MCP — [NeuronFeed](https://neuronfeed.com/startups/fixture)
- crmkit: CRM "headless" para agentes, sin UI ni SDK, API HTTP en texto plano, binario Go único con SQLite o Postgres, MCP en `POST /mcp` con OAuth 2.1 pero con una sola herramienta genérica `request` que llama a la API HTTP. Entidades: contactos, empresas, negocios, tickets, tareas, campañas, actividades; bitácora de auditoría y campos JSON personalizados. 43 estrellas, 3 forks, versión 0.x con cambios incompatibles posibles. Licencia MIT — [GitHub crmkit](https://github.com/crmkit/crmkit)
- "Open Tooling CRM": CRM local-first para agentes, SQLite, REST de 29 endpoints y MCP de 27 herramientas; única fuente es un post de dev.to, sin licencia hallada — [DEV](https://dev.to/pdparchitect/a-crm-made-for-ai-agents-not-for-humans-g6b)
- Salesforce "Headless 360": expone toda la plataforma como APIs, servidores MCP y comandos CLI para agentes de código; propietario (solo Agent Script pasará a open source) — [OODA Loop](https://oodaloop.com/briefs/technology/salesforce-launches-headless-360-to-turn-its-entire-platform-into-infrastructure-for-ai-agents/)

### Inferences
- La frase "Salesforce Headless 360" (API+MCP+CLI de toda la plataforma) es lo más cercano a la tesis de Hatch (toda función de UI invocable por agente), pero es propietario, enterprise y caro; valida la dirección.
- Los startups financiados compiten en ventas/GTM para startups de EE. UU.; nadie del grupo apunta a pyme latinoamericana ni a CRM+ERP.
- Los precios de 36-99 USD/usuario/mes muestran el ancla de mercado.

### Gaps
- No se verificó con fuente primaria el MCP de Day AI, Reevo, Clarify, Monaco ni Rox; ni el financiamiento de Clarify y Monaco.
- No hay datos de ingresos (ARR) de ninguno.
- No se halló ninguna afirmación de paridad total UI/agente.

## 2. Open source: CRM/ERP controlables por agentes y licencias

### Takeaway
Twenty es el único CRM open source con tracción real (~44-45K estrellas, AGPL-3.0) y MCP nativo, pero ese MCP está atado a Twenty Cloud. En Frappe/ERPNext, Odoo y EspoCRM el control por agentes lo dan servidores MCP comunitarios o de terceros, no oficiales.

### Cited Findings
- Twenty: ~44K a 45.5K estrellas en GitHub; licencia AGPL-3.0 (una fuente menos fiable dice otra cosa); semilla de 5 M USD en nov 2024 liderada por Runa Capital (total ~5.5 M); YC S23 — [Open Source Alternatives](https://www.opensourcealternatives.to/blog/best-open-source-crm), [Tech.eu](https://tech.eu/2024/11/19/twenty-secures-5m-to-challenge-crm-giants-with-open-source/), [doolpa](https://doolpa.com/article/twenty-crm)
- Twenty 2.0 (abril 2026): MCP nativo en espacios de Twenty Cloud (lectura y escritura de datos vía OAuth con Claude, ChatGPT, Cursor); SDK en código (`create-twenty-app`) para objetos, acciones de workflow, widgets; "AI skills and agents"; API REST y GraphQL; autohospedable. La fuente atribuye el MCP nativo a cloud, no queda claro si el self-host lo trae — [Chatgate](https://chatgate.ai/post/twenty-2-0), [folk.app](https://www.folk.app/articles/twenty-crm-mcp)
- Twenty: sin Serie A ni clientes nombrados en las fuentes halladas; una reseña dice que aún no reemplaza a Salesforce/HubSpot en enterprise — [doolpa](https://doolpa.com/article/twenty-crm)
- Servidores MCP comunitarios para Twenty: uno MIT (mhenry3164) y otro AGPL-3.0 (igorwarzocha), sin estrellas verificadas — [LobeHub](https://lobehub.com/fr/mcp/mhenry3164-twenty-crm-mcp-server)
- ERPNext/Frappe: servidor MCP comunitario de Casys-AI con 120 herramientas, MIT; otro en Go (vyogotech); paquete PyPI `erpnext-agent` (FastMCP; get/create_document, call_method) — [Foro Frappe](https://discuss.frappe.io/t/mcp-server-for-erpnext-120-tools-to-connect-ai-agents-to-your-erp/161198), [GitHub vyogotech](https://github.com/vyogotech/frappe-mcp-server)
- Frappe Assistant Core (AGPL-3.0, en el marketplace de Frappe Cloud) conecta ERPNext con Claude/ChatGPT; el publicador listado es paulclinton (aparenta ser comunitario). Frappe CRM tiene un MCP de terceros (`frappe-crm-mcp`, joehaddad2000); no se halló MCP oficial de Frappe — [Frappe Cloud](https://cloud.frappe.io/marketplace/apps/frappe_assistant_core), [PyPI](https://pypi.org/project/frappe-crm-mcp/0.0.3/)
- Odoo: no se halló MCP oficial de Odoo S.A.; hay módulos de terceros en Odoo Apps para v19 (Atharva "Odoo AI MCP Server" con OAuth 2.1, permisos por usuario, bitácora y aprobación de borrados; Elsner "MCP Pro" de pago con 30+ herramientas) y servidores independientes (PyPI `odoo-simple-mcp`, JSON-RPC y JSON-2 API de Odoo 19) — [Odoo Apps](https://apps.odoo.com/apps/modules/19.0/odoo_ai_mcp_server), [PyPI](https://pypi.org/project/odoo-simple-mcp/)
- EspoCRM: servidor MCP comunitario (zaphod-black/EspoMCP) con 47 herramientas y chatbot incrustado; también MCP gestionado por Zapier y Composio — [Glama](https://glama.ai/mcp/servers/@zaphod-black/EspoMCP)
- SuiteCRM y Krayin: no se hallaron servidores MCP en las búsquedas hechas — sin fuente.
- Folk: solo servidores MCP comunitarios sobre su API — [Glama](https://glama.ai/mcp/servers/@NimbleBrainInc/mcp-folk/tree/eaee4e149b8fdb3e45d5dcf3589f0c979a76fb3e)

### Inferences
- Patrón dominante: el MCP es una capa sobre la API REST/JSON-RPC existente, por lo que la cobertura equivale a la de la API, no a la de la UI.
- AGPL-3.0 (Twenty, Frappe Assistant Core) obliga a publicar cambios si se ofrece como servicio en red; MIT (crmkit, Casys ERPNext MCP) permite reusar sin esa carga. Relevante para quien construya sobre ellos; Hatch construye sobre Django propio, así que el riesgo es solo si copia código.
- El ecosistema Odoo ya demuestra demanda de MCP con permisos, auditoría y aprobación de borrados, rasgos que un producto con "sin límites" tendría que decidir cómo tratar.

### Gaps
- Estrellas, actividad y mantenimiento de los MCP comunitarios no verificados.
- No se verificó si el MCP nativo de Twenty funciona en self-host.
- Licencias exactas de Reevo/Lightfield/Day (propietarios, presumiblemente) no confirmadas.

## 3. Brechas y críticas (donde está el hueco)

### Takeaway
El hueco aparente: CRM+ERP pyme con acciones de negocio expuestas a agentes con paridad con la UI, en español/LatAm, con WhatsApp. Nada de lo hallado lo cubre, aunque la ausencia de evidencia en búsquedas limitadas no es prueba de inexistencia.

### Cited Findings
- Lightfield declara no estar orientado aún a enterprise con cientos de vendedores; público de 1 a 50 empleados y de 1 a 10 M USD de ARR — [SaaStr](https://www.saastr.com/saastr-ai-app-of-the-week-lightfield-the-ai-native-crm-that-killed-tomes-25-million-users-to-build-something-better/)
- Reevo cubre marketing, ventas y éxito del cliente, no inventario ni facturación — [Business Wire](https://businesswire.com/news/home/20251105759977/en/Reevo-Debuts-with-$80-Million-in-Funding-as-the-Only-AI-Native-GTM-Platform-Spanning-Marketing-Sales-and-Customer-Success)
- crmkit solo cubre entidades de ventas/soporte (sin inventario ni facturas) y expone al agente una sola herramienta genérica — [GitHub crmkit](https://github.com/crmkit/crmkit)
- Attio: las escrituras por MCP piden confirmación humana (control de seguridad por diseño) — [Truto](https://www.truto.one/blog/best-mcp-server-for-attio-in-2026)

### Inferences
- Ningún hallazgo menciona WhatsApp, facturación CFDI/fiscal mexicana, ni español como mercado; solo ausencia en estas fuentes, no confirmación de que no existan.
- Odoo y ERPNext cubren ERP pero su capa de agentes es de terceros y limitada por la API; ahí está el competidor real en CRM+ERP.
- La diferenciación defendible de Hatch sería: catálogo de acciones único (UI, MCP, asistente y CLI sobre la misma definición), paridad total y vertical LatAm; "sin límites" choca con la práctica del mercado (confirmación de escrituras, aprobación de borrados), así que conviene decidir explícitamente cómo se gobierna.

### Gaps
- Sin críticas de usuarios reales (Reddit, G2) verificadas; solo reseñas y comparativas de competidores.
- No se buscaron startups YC 2025-2026 más allá de Fixture, ni productos LatAm (Kommo, Clientify, etc.).
- Sin datos de clientes ni ingresos de ningún jugador.
