# Incumbentes CRM/ERP: qué tan controlables son por agentes de IA (corte: octubre 2026)

Nota metodológica: la mayoría de las cifras de precio vienen de blogs de terceros (no de las páginas oficiales); se marca cuando es así. Las páginas oficiales de Salesforce (developer.salesforce.com) devolvieron 403 al fetch, así que lo de Salesforce se apoya en prensa y terceros.

## 1. ¿Tiene cada plataforma un servidor MCP oficial, solo lectura o lectura/escritura, y qué cubre y qué no?

### Takeaway
Todos los grandes ya tienen MCP oficial con escritura (Salesforce GA abr-2026, HubSpot GA abr-2026, Pipedrive jun-2026, Dataverse GA nov-2025, NetSuite, monday, Zoho), pero la escritura casi siempre cubre registros de datos y no la configuración ni el dinero. Los únicos que declaran cubrir más (Salesforce Headless 360 con "Setup", Dataverse con crear/modificar tablas, Zoho con servidores de personalización y automatización) lo hacen con matices: beta, fuente de prensa o vendor, o preview. Odoo y SAP B1 van detrás (MCP nuevo y con 5 herramientas por defecto; muestra de código no productiva).

### Cited Findings

**Salesforce**
- Servidores MCP alojados: beta en oct-2025, GA en abril 2026 (fecha exacta 29-abr-2026 viene de un solo blog de terceros), requieren Enterprise Edition o superior — [Salesforce dev blog (beta)](https://developer.salesforce.com/blogs/2025/10/salesforce-hosted-mcp-servers-are-in-beta-today); [Truto](https://truto.one/blog/best-mcp-server-for-salesforce-hosted-mcp-vs-unified-api-2026/); [Growth Method](https://growthmethod.com/salesforce-mcp-server/)
- Servidores estándar preconfigurados: SObject All (CRUD, query, search sobre cualquier objeto), Metadata Experts, Salesforce API Context y Headless 360 (beta) que "expone Setup y capacidades de plataforma". Flows y acciones Apex requieren servidor personalizado configurado por el admin — [Growth Method](https://growthmethod.com/salesforce-mcp-server/)
- Los conjuntos de herramientas de los servidores estándar son fijos ("their tool sets cannot be modified"); el alta es manual por cliente (External Client App, scopes OAuth, permission sets), lo que dificulta el aprovisionamiento multi-tenant — [Truto](https://truto.one/blog/best-mcp-server-for-salesforce-hosted-mcp-vs-unified-api-2026/)
- Headless 360, lanzado el 15-abr-2026 (TDX 2026): Salesforce afirma que cada capacidad de la plataforma es una API, herramienta MCP o comando CLI; 60+ herramientas MCP nuevas y 30+ skills de código; funciona con Claude Code, Cursor, Codex, Windsurf — [VentureBeat](https://venturebeat.com/ai/salesforce-launches-headless-360-to-turn-its-entire-platform-into-infrastructure-for-ai-agents); [ppc.land](https://ppc.land/salesforce-headless-360-kills-the-browser-and-opens-everything-to-ai-agents); [TechWyse](https://www.techwyse.com/news/industry-news/salesforce-headless-360-tdx-2026-announcement)
- "Todas las capacidades" es afirmación del vendor, no inventario verificado; VentureBeat no detalla cómo se exponen Setup, permisos o facturación — [VentureBeat](https://venturebeat.com/ai/salesforce-launches-headless-360-to-turn-its-entire-platform-into-infrastructure-for-ai-agents)
- Un cofundador de Salesforce citado dice no estar "at all sure" de que MCP siga siendo el estándar y sugiere que CLI puede ser igual o mejor; por eso ofrecen API + CLI + MCP — [VentureBeat](https://venturebeat.com/ai/salesforce-launches-headless-360-to-turn-its-entire-platform-into-infrastructure-for-ai-agents)

**HubSpot**
- MCP remoto (mcp.hubspot.com) GA el 13-abr-2026; solo OAuth 2.1 con PKCE — [HubSpot changelog](https://developers.hubspot.com/changelog/remote-hubspot-mcp-server-is-now-generally-available)
- Escribe (crear/actualizar): contactos, empresas, negocios, tickets, line items, productos, y actividades (llamadas, reuniones, notas, tareas, correos) — [HubSpot changelog](https://developers.hubspot.com/changelog/remote-hubspot-mcp-server-is-now-generally-available)
- Solo lectura: quotes, invoices, orders, carts, subscriptions, segmentos (listas), campañas, landing pages, blog posts, páginas de sitio, eventos de marketing — [HubSpot changelog](https://developers.hubspot.com/changelog/remote-hubspot-mcp-server-is-now-generally-available)
- Con "sensitive data" activo, los objetos de actividad quedan bloqueados en el MCP (las APIs normales no se afectan). El changelog se corrigió el 15-abr-2026 en la parte de lectura/escritura — [HubSpot changelog](https://developers.hubspot.com/changelog/remote-hubspot-mcp-server-is-now-generally-available)
- Un blog de proveedor reporta que no soporta objetos personalizados (fuente única, sin verificar contra docs) — [Scalekit](https://www.scalekit.com/blog/hubspot-mcp-vs-api)
- Prueba práctica (1-sep-2026, vía buscador de terceros): las escrituras pasan por un paso de confirmación; la lista de herramientas varía por cuenta; un tipo de objeto incorrecto devuelve cero resultados indistinguible de "sin datos" — [resumen de búsqueda sobre tldv/Scalekit](https://tldv.io/blog/hubspot-mcp/) (fuente secundaria)
- Hay un MCP local separado para desarrolladores (GA feb-2026), distinto del remoto — [tldv](https://tldv.io/blog/hubspot-mcp/)

**Zoho CRM / Zoho One**
- Zoho anunció en jul-2025 Zia Agents (25+ prediseñados), constructor no-code y un servidor MCP para agentes de terceros, en acceso anticipado con GA esperada a fines de 2025 — [Silicon UK (nota de prensa)](https://www.silicon.co.uk/press-release/zoho-launches-zia-llm-and-deepens-ai-portfolio-with-prebuilt-agents-custom-agent-builder-mcp-and-marketplace)
- CRM tiene MCP integrado con cinco servidores prediseñados; nombrados cuatro: Data Insights (solo lectura), Data Operations (crear/actualizar, masivo, conversión de leads, duplicados), Module Customization y Workflow & Process Automation (configuran el CRM y reglas de automatización). El quinto no se identificó — [Zoho community](https://help.zoho.com/portal/en/community/topic/zoho-crm-with-built-in-mcp-support)
- Acciones atadas a los roles/permisos del usuario autenticado, OAuth — [Zoho community](https://help.zoho.com/portal/en/community/topic/zoho-crm-with-built-in-mcp-support)
- Zoho MCP también expone Bigin y otras apps desde un solo servidor — [Zoho community (Bigin)](https://help.zoho.com/portal/en-gb/community/topic/introducing-zoho-mcp-for-bigin)

**Microsoft Dynamics 365 / Dataverse**
- Servidor MCP remoto de Dataverse en `https://{org}.crm.dynamics.com/api/mcp`. Herramientas: search_data, search (esquemas), create_record, update_record, delete_record, create_table, update_table, delete_table, read_query (SQL SELECT), describe, upsert_skill, delete_skill, subida/descarga de archivos. Clientes: Copilot Studio, GitHub Copilot, Claude Desktop/Code — [Microsoft Learn](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/data-platform-mcp)
- Delete de registros y de tablas "solo tras aprobación explícita del usuario" (guardarraíl en la herramienta) — [Microsoft Learn](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/data-platform-mcp)
- GA en Ignite 2025 (nov-2025) — [MS Dynamics World vía búsqueda](https://msdynamicsworld.com/node/37209) (secundaria)
- ERP (Finance & Operations): servidor MCP dinámico en preview; el estático (13 herramientas) se retira en 2026 — [Microsoft Learn release plan](https://learn.microsoft.com/en-us/dynamics365/release-plan/2025wave1/finance-supply-chain/finance-operations-crossapp-capabilities/build-agents-dynamics-365-finance-operations-model-context-protocol)
- Business Central: MCP con acceso solo lectura por defecto a las API pages expuestas; crear/modificar/borrar/acciones se habilitan explícitamente; OAuth2+PKCE con Entra ID — [ERP Software Blog](https://erpsoftwareblog.com/2026/08/dynamics-365-business-central-ai-agents-mcp-guide/) (secundaria)
- Directions on Microsoft: los servidores MCP de Dynamics son una primera versión de alcance limitado y "agregan costos nuevos" — [Directions on Microsoft](https://www.directionsonmicrosoft.com/reports/dynamics-365-mcp-servers-show-strategic-development-shift/) (solo el extracto de búsqueda)

**Pipedrive**
- MCP nativo oficial lanzado el 30-jun-2026, disponible en todos los planes, OAuth: buscar deals/contactos/organizaciones/leads, crear y actualizar registros, convertir leads a deals, gestionar actividades; respeta permisos del usuario y deja bitácora de cambios — [Pipedrive newsroom](https://www.pipedrive.com/en/newsroom/pipedrive-launches-native-mcp-server-bringing-crm-workflows-directly-into-ai-assistants)
- El anuncio no dice si soporta borrar registros ni cambiar configuración — [Pipedrive newsroom](https://www.pipedrive.com/en/newsroom/pipedrive-launches-native-mcp-server-bringing-crm-workflows-directly-into-ai-assistants)
- Antes del oficial existían servidores comunitarios (p. ej. Osher, ene-2026; Teapot-Agency con ~20 operaciones de escritura sobre API v1; WillDent, solo lectura por defecto) — [Osher](https://osher.com.au/blog/pipedrive-mcp-server-released/); [WillDent GitHub](https://github.com/WillDent/pipedrive-mcp-server)

**monday CRM**
- Platform MCP alojado oficial (60+ herramientas, cada una con GraphQL equivalente); lee y escribe (crear items, valores de columna, tableros); también existe un servidor local npm en beta y un skill de timeline de CRM para registrar llamadas/reuniones/notas en deals, contactos, leads y cuentas — [monday dev docs](https://developer.monday.com/api-reference/docs/mondaycom-mcp); [monday MCP integration](https://developer.monday.com/apps/docs/mondaycom-mcp-integration)
- Auth: token de API, OAuth propio o registro dinámico de cliente; admins aprueban conexiones MCP adicionales — [monday dev docs](https://developer.monday.com/api-reference/docs/mondaycom-mcp)

**Odoo**
- MCP oficial documentado para saas-19.4 (y 20.0 según un post de foro): el servidor es la propia base de datos en `/mcp`; clave de API con alcance "MCP"; clientes documentados: Claude Desktop/Code, Antigravity, Codex — [Odoo docs saas-19.4](https://www.odoo.com/documentation/saas-19.4/applications/productivity/ai/mcp_server.html)
- Por defecto expone solo 5 herramientas (Get Fields, Get Models, Retrieve initial context, Search, Read group); otras server actions se vuelven herramientas marcando "Available in MCP" — [FactualMinds](https://www.factualminds.com/blog/amazon-bedrock-odoo-integration/); [foro Odoo](https://www.odoo.com/forum/help-1/odoo-mcp-server-overview-awesome-list-309347)
- El checkbox "Readonly Tool" solo avisa al cliente que puede ejecutarse sin aprobación; no oculta ni bloquea la herramienta — [FactualMinds](https://www.factualminds.com/blog/amazon-bedrock-odoo-integration/) (un solo blog)
- Un post de foro dice que en Odoo 20 Enterprise el MCP viene con la app AI y requiere plan Custom (no verificado en docs oficiales) — [foro Odoo](https://www.odoo.com/forum/help-1/odoo-mcp-server-overview-awesome-list-309347)
- Comunitarios (no oficiales): ivnvxd/mcp-server-odoo (MPL-2.0, ~303 estrellas según un directorio), tuanle96/mcp-odoo, odoo-simple-mcp (JSON-RPC / JSON-2 de Odoo 19), un módulo de la tienda "Odoo AI MCP Server" y uno comercial de ECOSIRE desde USD 499 — [Enterprise DNA](https://enterprisedna.co/directories/mcp/ivnvxd-mcp-server-odoo); [PyPI](https://pypi.org/project/odoo-simple-mcp/); [Odoo Apps](https://apps.odoo.com/apps/modules/19.0/odoo_ai_mcp_server); [ECOSIRE](https://ecosire.com/es/apps/odoo/odoo-ai-agent-mcp)

**SAP Business One / NetSuite**
- NetSuite: AI Connector Service (MCP) con SuiteApp "MCP Standard Tools": ns_createRecord, ns_getRecord, ns_getRecordTypeMetadata, ns_updateRecord, reportes, búsquedas guardadas, SuiteQL solo lectura. Requiere Server SuiteScript, OAuth 2.0 y REST Web Services. Se pueden crear herramientas personalizadas (SuiteScript) y hay "MCP Apps" con UI — [Oracle: MCP Standard Tools](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_143403258.html); [Oracle: AI Connector](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_7200233106.html); [Techzine](https://www.techzine.eu/news/applications/140095/netsuite-expands-ai-connector-service-with-mcp-apps)
- Los tools estándar no incluyen delete ni transiciones de flujo (aprobar, contabilizar) en lo listado; esto es lo que lista la doc, no una prueba de ausencia — [Oracle: MCP Standard Tools](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_143403258.html)
- SAP Business One: FP2608 (10.0) trae un servidor MCP de muestra sobre Service Layer con descubrimiento progresivo de entidades y CRUD, "solo para referencia y aprendizaje"; antes de FP2608 SAP no ofrecía MCP — [Glama (listado de la muestra)](https://glama.ai/mcp/servers/mk1q464km9); [innfactory](https://innfactory.ai/en/services/companygpt/integrations/sap-business-one/) (la página puede ser previa a FP2608)
- Hay MCP comunitarios sobre Service Layer (algunos solo lectura por defecto) — [Glama SAP B1](https://glama.ai/mcp/servers/fta3kbeib8)
- SAP (línea mayor): Joule Studio puede generar un MCP desde una API OData/REST existente y los agentes Joule consumen MCP externos — [SAP Architecture Center](https://architecture.learning.sap.com/docs/ref-arch/d2ba1e); [SAP Learning](https://learning.sap.com/courses/introducing-joule-studio-in-sap-build/leveraging-custom-joule-agents-for-complex-multi-step-business-workflows)

### Inferences
- El patrón común es "CRUD de registros vía MCP". Ninguna fuente verificada muestra a un incumbente cubriendo en MCP dinero (cobros, reembolsos, conciliación) o permisos/roles como acción de primera clase; los que más se acercan a configuración son Dataverse (create/update_table), Zoho (servidores de personalización/automatización) y Salesforce Headless 360 (Setup, beta).
- Para Hatch: "toda función de UI es una acción invocable" es el diferencial real frente a Pipedrive, HubSpot, Odoo, B1 y NetSuite. Frente a Salesforce, Dataverse y Zoho la diferencia es de grado, y hay que decirlo con cuidado.
- Salesforce hedgea entre MCP, API y CLI: conviene que el motor de acciones de Hatch no dependa solo de MCP (una sola definición de acción, varias superficies).

### Gaps
- No se pudo abrir developer.salesforce.com (403): lista exacta de herramientas de cada servidor estándar y de Headless 360 no verificada contra docs oficiales.
- Quinto servidor MCP de Zoho CRM no identificado; GA real del MCP/Zia Agents de Zoho no confirmada en fuente oficial.
- Docs oficiales de Odoo: no se leyó la página "Available MCP tools" ni la restricción de plan.
- No se verificó si el MCP de Pipedrive soporta delete.
- Cobertura de MCP de NetSuite/B1 sobre pagos y flujos de aprobación no encontrada.

## 2. Paridad de la API pública con la UI (¿hay funciones solo de UI?)

### Takeaway
Las APIs de datos son amplias en todos, pero ninguna fuente confirma paridad total con la UI; la brecha típica está en configuración, permisos, flujos y facturación. Salesforce (Headless 360) y Odoo (JSON-2/ORM) son los más cercanos a "todo es accionable". La evidencia de funciones solo-UI es escasa porque casi nadie la documenta.

### Cited Findings
- Salesforce afirma que con Headless 360 "cada capacidad" está en API/MCP/CLI, pero esa paridad es una afirmación de marketing sin inventario independiente — [VentureBeat](https://venturebeat.com/ai/salesforce-launches-headless-360-to-turn-its-entire-platform-into-infrastructure-for-ai-agents)
- Salesforce impone límites de API: máx. 25 solicitudes largas (>20 s) concurrentes en producción y 5 en dev orgs; 10 min por llamada — [Truto](https://truto.one/blog/best-mcp-server-for-salesforce-hosted-mcp-vs-unified-api-2026/)
- HubSpot: el MCP deja de lado cotizaciones, facturas, pedidos, suscripciones y contenido de marketing (solo lectura) aunque la API estándar los maneja en parte; las APIs normales no se bloquean con sensitive data — [HubSpot changelog](https://developers.hubspot.com/changelog/remote-hubspot-mcp-server-is-now-generally-available)
- Dataverse: el MCP cubre esquema (tablas) y datos; la superficie de herramientas cambió y se retiraron describe_table/list_tables/fetch, rompiendo listas allow/deny por nombre — [Microsoft Learn](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/data-platform-mcp)
- Odoo 19: API externa JSON-2 (reemplaza XML-RPC/JSON-RPC) que expone el ORM; el MCP oficial es una capa nueva sobre server actions — [odoo-simple-mcp PyPI](https://pypi.org/project/odoo-simple-mcp/); [Odoo docs](https://www.odoo.com/documentation/saas-19.4/applications/productivity/ai/mcp_server.html)
- SAP B1 Service Layer: bien construida pero con paginación por defecto de 20 entidades, payload completo sin `$select`, SSL autofirmado y conexión por compañía; un agente que ignora la paginación queda "confidently wrong" — [ChatFin](https://chatfin.ai/blog/what-we-learned-connecting-ai-agents-to-sap-business-one/) (vendor que vende la integración)
- monday: cada llamada MCP cuenta contra el límite diario de API de la cuenta — [monday dev docs](https://developer.monday.com/api-reference/docs/mondaycom-mcp)
- Zoho: cada herramienta MCP consume créditos de API de la suscripción; 1 crédito por llamada típico, 5 por Convert Lead; base Enterprise/Zoho One 50,000 + 1,000 por usuario, tope 5,000,000 / 24 h — [Zoho CRM API limits](https://www.zoho.com/crm/developer/docs/api/v5/api-limits.html?crmprod=1); [Zoho MCP pricing](https://www.zoho.com/mcp/pricing.html)

### Inferences
- Probar paridad exige una auditoría propia por plataforma; ninguna fuente la hace. Afirmar "los incumbentes tienen funciones solo-UI" sería extrapolación; lo defendible es "no publican paridad verificable".
- Los límites de API (Salesforce, monday, Zoho) convierten al agente en consumidor de la misma cuota que los humanos: el costo de un agente "completo" crece con el número de llamadas.

### Gaps
- Sin lista documentada de funciones solo-UI por plataforma. Sin análisis independiente de paridad.

## 3. Agentes nativos: autonomía, guardarraíles, precios

### Takeaway
Los agentes nativos son reales pero con guardarraíles y precios por consumo (créditos/acciones/conversaciones), y varios siguen en beta o preview. Los precios son volátiles y las cifras vienen mayormente de blogs de terceros.

### Cited Findings
- Agentforce: Flex Credits a USD 500 por 100,000 créditos, 20 créditos (~USD 0.10) por acción estándar y 30 por voz; add-ons por usuario ~USD 125 (Sales/Service/Field Service) o 150 (Industries); Agentforce 1 Editions desde USD 550 usuario/mes; el modelo viejo de USD 2 por conversación aún se cita; no se pueden mezclar Flex Credits y Conversations en una misma org — [eesel](https://www.eesel.ai/blog/agentforce-pricing); [Redress Compliance](https://redresscompliance.com/salesforce-agentforce-licensing-guide-2026.html) (terceros; las fuentes discrepan en si el modelo por conversación es legado)
- Agentforce se mueve de licencia por asiento a consumo — [VentureBeat](https://venturebeat.com/ai/salesforce-launches-headless-360-to-turn-its-entire-platform-into-infrastructure-for-ai-agents)
- Guardarraíles Agentforce: Agent Script (DSL, máquina de estados con pasos deterministas vs razonamiento LLM, GA y open-source), Testing Center, Custom Scoring Evals, A/B Testing API — [VentureBeat](https://venturebeat.com/ai/salesforce-launches-headless-360-to-turn-its-entire-platform-into-infrastructure-for-ai-agents)
- El MCP alojado de Salesforce es "human-in-the-loop por diseño" y no soporta agentes autónomos en segundo plano (según un tercero) — [Truto](https://truto.one/blog/best-mcp-server-for-salesforce-hosted-mcp-vs-unified-api-2026/)
- HubSpot Breeze: créditos a USD 10 por 1,000 (USD 9 anual); Customer Agent ~100 créditos (~USD 1) por conversación según la mayoría, otra fuente dice ~50 créditos; Data Agent ~10 créditos por respuesta; asignación mensual Pro 3,000 y Enterprise 5,000 créditos (apoyado por el comunicado a inversionistas), sin acumulación; agentes en beta pueden empezar a consumir con 30 días de aviso — [eesel](https://www.eesel.ai/blog/hubspot-ai-agent-pricing-2026); [HubSpot IR](https://ir.hubspot.com/node/14426/pdf)
- Dynamics: Dataverse MCP se cobra desde el 15-dic-2025 cuando lo usan agentes creados fuera de Copilot Studio; no se cobra con licencias Dynamics 365 Premium o Microsoft 365 Copilot USL; search_data se factura como "Tenant graph grounding" y el resto a la tarifa "Text and generative AI tools (basic)" por 10 respuestas — [Microsoft Learn](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/data-platform-mcp)
- Dynamics: paquetes de 25,000 Copilot Credits y pago por uso; agentes de Copilot Studio para Teams/SharePoint/M365 Copilot incluidos con la licencia M365 Copilot — [Licensing School guía jul-2026](https://www.licensingschool.co.uk/wp-content/uploads/2026/07/Microsoft-Copilot-Studio-Licensing-Guide-July-2026.pdf) (tercero)
- Business Central: agentes integrados (Sales Order, Payables, Expense); Expense Agent a 50 Copilot Credits por recibo, en preview pública desde mayo-2026 solo en inglés de EE. UU.; corre sobre modelos de Anthropic (requiere habilitar subprocesador); agentes personalizados por consumo — [ERP Software Blog](https://erpsoftwareblog.com/2026/08/dynamics-365-business-central-ai-agents-mcp-guide/) (secundaria)
- Zoho: MCP sin costo de licencia, usa el límite de API de la suscripción; Agent Studio gratis y uso con créditos prepago a 1,000 créditos por USD (no confirmado en página oficial) — [Zoho MCP pricing](https://www.zoho.com/mcp/pricing.html); [Layer3 Labs](https://www.layer3labs.io/guides/zoho-zia-explained) (tercero)
- Odoo 19: agentes de IA nativos que conocen documentos y actúan en la base (crear leads, llenar campos) — [resumen de búsqueda sobre reseña de terceros](https://odoo.vkdata.dk/en_GB/release-note19) (secundaria, sin verificar)
- Pipedrive: no se encontró un producto de agente autónomo propio más allá del MCP — [Pipedrive newsroom](https://www.pipedrive.com/en/newsroom/pipedrive-launches-native-mcp-server-bringing-crm-workflows-directly-into-ai-assistants)
- Dataverse: el MCP exige aprobación explícita del usuario para delete_record y delete_table — [Microsoft Learn](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/data-platform-mcp)

### Inferences
- Todos cobran por consumo (créditos); un asistente interno propio en Hatch cuesta tokens del modelo, no una tarifa por acción de un tercero: argumento comercial.
- Los guardarraíles duros documentados son pocos (confirmación de escrituras en HubSpot, aprobación de deletes en Dataverse, flag solo-aviso en Odoo); lo demás es permiso del usuario más pruebas.

### Gaps
- No se encontró una tarifa oficial publicada para Zia Agents, Breeze actualizada, ni Agentforce desde la página oficial. Precios de NetSuite/B1 para agentes no encontrados. monday: no se verificó el precio de sus agentes.

## 4. Modelo de permisos del agente

### Takeaway
El modelo dominante en los MCP oficiales es "el agente actúa como el usuario autenticado y hereda sus permisos" (OAuth). Los agentes nativos (Salesforce, Business Central) usan identidades de agente propias en parte de los casos. Pocos ofrecen scopes por herramienta separados del rol.

### Cited Findings
- Salesforce MCP: cada transacción corre con la identidad del usuario autenticado; aplican CRUD, seguridad a nivel de campo y reglas de compartición; el audit trail muestra al humano — [Truto](https://truto.one/blog/best-mcp-server-for-salesforce-hosted-mcp-vs-unified-api-2026/)
- HubSpot: "los usuarios solo pueden acceder o modificar registros que ya tienen permiso de ver o editar" — [HubSpot changelog](https://developers.hubspot.com/changelog/remote-hubspot-mcp-server-is-now-generally-available)
- Zoho: limitado por roles/permisos CRM del usuario, y el admin escoge qué herramientas se exponen en el servidor MCP — [Zoho community](https://help.zoho.com/portal/en/community/topic/zoho-crm-with-built-in-mcp-support); [guía de terceros](https://zoho.citizenmemorials.com/part/ai/chapter/12)
- Pipedrive: permisos del usuario y registro de cada acción en el change log — [Pipedrive newsroom](https://www.pipedrive.com/en/newsroom/pipedrive-launches-native-mcp-server-bringing-crm-workflows-directly-into-ai-assistants)
- Odoo: cada solicitud se autentica contra la identidad y permisos del usuario dueño de la clave; la clave tiene alcance MCP; se recomienda una clave aparte de la de JSON-2 — [Odoo docs](https://www.odoo.com/documentation/saas-19.4/applications/productivity/ai/mcp_server.html); [FactualMinds](https://www.factualminds.com/blog/amazon-bedrock-odoo-integration/)
- NetSuite: acceso según el rol del usuario; Oracle avisa que quien tenga el permiso "MCP Server Connection" puede actuar sobre cualquier registro disponible en REST si su rol lo permite, y recomienda un rol aparte y acotado — [Oracle](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_143403258.html)
- Business Central: acciones bajo el usuario real; no se describe un usuario de agente separado en el MCP; escritura debe habilitarse explícitamente — [ERP Software Blog](https://erpsoftwareblog.com/2026/08/dynamics-365-business-central-ai-agents-mcp-guide/)
- SAP B1: error común es usar una cuenta admin para el agente; se recomienda empezar read-only y dar escritura solo en UAT — [ChatFin](https://chatfin.ai/blog/what-we-learned-connecting-ai-agents-to-sap-business-one/)
- monday: tokens de API (personales), OAuth propio o registro dinámico; no se detalló alcance por herramienta — [monday dev docs](https://developer.monday.com/api-reference/docs/mondaycom-mcp)

### Inferences
- "Actuar como el usuario" implica que el agente puede hacer todo lo que el humano, sin distinguir una acción hecha por IA de una manual salvo por bitácora (Pipedrive, Salesforce). Un diferencial posible de Hatch: scopes por acción, identidad de agente separada y aprobación por clase de acción (dinero, borrado).

### Gaps
- No se verificó si Salesforce/Agentforce usa un "agent user" separado en los agentes nativos (no se abrieron docs oficiales).

## 5. Limitaciones, quejas y crítica de analistas

### Takeaway
La crítica se concentra en madurez (betas), costo, calidad de datos y cuota de API, no en una falta total de acceso. Faltan críticas independientes y específicas sobre control de agentes; mucho material es de proveedores que venden alternativas.

### Cited Findings
- Gartner (oct-2026, resumen): los líderes de aplicaciones tienen dificultad para decidir entre capacidades nativas de Agentforce o alternativas de terceros; éxito depende de gobierno, datos y automatización madura — [Gartner abstract](https://www.gartner.com/en/documents/8476145)
- Gartner (jul-2026, tema general): el valor de los agentes está en casos dinámicos con bajo impacto de error; se cita (vía un artículo alemán, sin verificar) que más del 40% de proyectos de agentes se abandonarán a fines de 2027 — [Gartner abstract](https://www.gartner.com/en/documents/6153691); [Dr. Web](https://www.drweb.de/agentforce-partner-umsatz-td-cowen/)
- Encuesta de socios TD Cowen (vía Dr. Web): ningún encuestado nombró a Agentforce como motor de sus propios negocios — [Dr. Web](https://www.drweb.de/agentforce-partner-umsatz-td-cowen/) (secundaria)
- Primeros clientes de Salesforce hallaron agentes frágiles, con cambios que exigen volver a probar; la tensión de pedir resultados deterministas a sistemas probabilísticos — [VentureBeat](https://venturebeat.com/ai/salesforce-launches-headless-360-to-turn-its-entire-platform-into-infrastructure-for-ai-agents)
- Una cifra de que solo el 8% de clientes elegibles de Agentforce están en producción aparece en una reseña de un competidor y no se verificó en fuente primaria — [11x](https://www.11x.ai/guides/agentforce-review) (competidor)
- Salesforce no publicó precios ni SLAs separados para la capa MCP más allá del requisito de edición — [Growth Method](https://growthmethod.com/salesforce-mcp-server/)
- Directions on Microsoft: los MCP de Dynamics son una primera versión, de alcance limitado, que cambiará, y añaden costos — [Directions on Microsoft](https://www.directionsonmicrosoft.com/reports/dynamics-365-mcp-servers-show-strategic-development-shift/)
- Cambios de superficie rompen configuraciones: Dataverse renombró/retiró herramientas MCP — [Microsoft Learn](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/data-platform-mcp)
- HubSpot: herramientas varían por cuenta y objeto incorrecto devuelve vacío silencioso — [tldv](https://tldv.io/blog/hubspot-mcp/) (secundaria)
- Odoo: el flag "readonly" no impide ejecución; adopción de MCP comunitarios aún baja en estrellas y mantenimiento — [FactualMinds](https://www.factualminds.com/blog/amazon-bedrock-odoo-integration/); [Enterprise DNA](https://enterprisedna.co/directories/mcp/ivnvxd-mcp-server-odoo)
- Salesforce: sector software en caída (~28% desde el pico del ETF) y amenaza de CRMs baratos "vibe-coded"; el propio artículo es en gran parte promocional — [VentureBeat](https://venturebeat.com/ai/salesforce-launches-headless-360-to-turn-its-entire-platform-into-infrastructure-for-ai-agents)

### Inferences
- Las quejas verificables son operativas (cuota de API, renombres de herramientas, betas, costos); no hay evidencia sólida de que falten endpoints críticos, pero tampoco de lo contrario.
- Huecos de mercado defendibles para Hatch: costo previsible, acciones estables y versionadas, y un contrato único de acciones para UI/MCP/CLI/asistente.

### Gaps
- No hay reseñas independientes de foros de desarrolladores (Stack Exchange, Reddit, Trailblazer) sobre límites de agentes; el buscador devolvió casi solo blogs de proveedores.
- Forrester: ningún informe sobre Agentforce encontrado.
- Zoho One, monday CRM, NetSuite y B1: sin crítica independiente específica sobre agentes.
