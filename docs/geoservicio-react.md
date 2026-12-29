# GeoServicio — integración React

## Origen

Migración del archivo **GeoServicio_Consulta_Parroquias_Portable.html** recibido
del usuario. El archivo contiene 23.452 referencias, 24 provincias y 223
cantones, con sus metadatos de fuentes, auditorías, alias y equivalencias de
macrozonas. No se asignan parroquias por inferencia cuando existen conflictos.

## Acceso

Módulo independiente `/geoservicio` en el hub de SGI. Recursos de la matriz
de permisos: `geoservicio` (acceso) y `geo_consulta` (consulta).

## Carga inicial (una única vez después del despliegue)

El archivo HTML adjunto al chat no se copia automáticamente a los archivos
estáticos del repositorio ni a la base de datos remota.

1. Iniciar sesión como **administrador**.
2. Abrir **GeoServicio** desde el hub.
3. Usar **Importar HTML** y elegir el archivo portátil original.
4. Confirmar el número de referencias y la cobertura.
5. Consultar parroquias por **provincia → cantón → referencia**.

La importación se realiza mediante
`POST /api/geoservicio/catalogo/importar` (máximo 13 MB). El backend extrae
únicamente el script JSON `geo-catalogo`, valida el esquema básico y guarda
los registros en MongoDB con versión. Los usuarios siguen leyendo la versión
anterior hasta que la carga nueva haya terminado correctamente. Si el mismo
archivo se vuelve a importar, se detecta por SHA-256.

**No es necesario sincronizar con Emergent para hacer la importación en el
futuro**, pero sí será necesario desplegar primero el código del módulo.

## Búsqueda

El motor conserva los niveles de puntuación del HTML:

- Exacta: 120.
- Inicio de nombre: 96.
- Cadena contenida: 87.
- Palabras completas: 78.
- Prefijos de palabras: 70.
- Nombres parecidos (distancia de edición): menos de 70.

También conserva categorías y filtro de similitud, prioriza coincidencias
exactas, advierte sobre referencias que aparecen en distintas parroquias,
y bloquea la equivalencia única cuando existen códigos en conflicto,
registros agrupados, rutas múltiples o datos territoriales insuficientes.

**Nunca se confirma automáticamente una ruta por una referencia próxima.**
El asesor debe verificar barrio y calles con el cliente.

## API

- `GET /api/geoservicio/catalogo`: cobertura y fuentes.
- `GET /api/geoservicio/buscar?provincia=...&canton=...&q=...`: coincidencias y macrozona orientativa o pendiente de validar.
- `POST /api/geoservicio/catalogo/importar`: carga controlada solo por admin.

## Pruebas

`cd backend && python -m unittest discover -s tests -p 'test_geoservicio.py' -v`

GitHub Actions incluye estas pruebas y la compilación React.

## Alcance

Esta primera versión proporciona **consulta geográfica independiente**.
No escribe en CRM Creatio, no asigna automáticamente rutas ni modifica el
catálogo maestro externo; esas integraciones deberán tratarse por separado.
