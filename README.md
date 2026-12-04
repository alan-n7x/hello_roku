# Hello World Roku

Canal Roku em **BrightScript + SceneGraph** que mostra um "Hello World" na tela,
com empacotamento e deploy automatizados via um CLI em Python (só biblioteca
padrão, sem dependências).

```
.
├── manifest                        # título + versão (fonte da verdade)
├── source/main.brs                 # sub Main() -> cria roSGScreen e o MainScene
├── components/
│   ├── MainScene.xml               # Scene com Label centralizado
│   └── MainScene.brs               # init() + setFocus
├── images/                         # ícones da grade (channel-poster_*) + splash-screen_*
├── img/                            # imagens de referência (não usadas no canal)
├── tools/roku.py                   # CLI: validate, package, verify, bump, deploy, watch, ...
├── tools/make_assets.py            # regenera images/ (placeholders nos tamanhos da Roku)
├── .github/workflows/build.yml     # CI: valida, empacota, testa e publica a release
├── Makefile                        # atalhos (`make help` lista tudo)
├── README.md
├── LICENSE                         # MIT
└── dist/                           # artefatos gerados (fora do git)
```

## Requisitos

- TV acessível na rede local, com **modo desenvolvedor** ativado em
  *Configurações → Sistema → Avançado → Configurações de desenvolvedor*
  (*Enable installer*).
- `ROKU_IP` (ou `--ip`) e, para instalar, as credenciais do modo desenvolvedor:
  usuário **`rokudev`** (fixo, definido pelo Roku — não dá para trocar) + a
  **senha** que você definiu na TV (`ROKU_DEV_PASSWORD` ou `--password`). Não é
  a senha da conta Roku. O CLI já envia o usuário `rokudev` sozinho; você só
  informa a senha.
- Python 3.11+ (o CLI usa só a biblioteca padrão).
- Opcional: `Pillow`, apenas para regenerar `images/` com
  `python3 tools/make_assets.py`.

## Comandos

```bash
make help                             # lista os atalhos disponíveis
make devices                          # descobre a TV (SSDP, com fallback de varredura ECP)
make validate                         # checa manifest, entrypoint e referências pkg:/
make package                          # gera dist/hello-world-roku-1.0.0.zip + build.json
make verify                           # testa o zip: estrutura, refs pkg:/ e sha256
make check                            # pipeline completo: validate + package + verify
make bump PART=build                  # 1.0.0 -> 1.0.1: versao + commit + tag + push
make bump PART=minor ARGS="--dry-run" # mostra o plano sem alterar nada
make deploy IP=192.168.2.103          # build + install + launch
make deploy IP=192.168.2.103 ARGS="--logs 20"
make watch IP=192.168.2.103           # redeploy ao salvar (Ctrl+C para parar)
make logs IP=192.168.2.103            # console de debug (telnet 8085)
make clean
```

Equivalente direto:

```bash
python3 tools/roku.py package
python3 tools/roku.py deploy --ip 192.168.2.103 --logs 20
ROKU_IP=192.168.2.103 ROKU_DEV_PASSWORD='...' python3 tools/roku.py deploy
```

## Referência de comandos

Tudo o que o `make` faz também existe direto no CLI. Use `--help` para detalhes:
`python3 tools/roku.py <comando> --help`.

| Comando | O que faz | Opções |
| --- | --- | --- |
| `validate` | checa `manifest`, `sub Main()` e referências `pkg:/` | `--include`, `--quiet` |
| `package` | gera `dist/<slug>-<versao>.zip` + `dist/build.json` | `--include`, `--quiet` |
| `verify` | abre o zip e confere estrutura, refs e sha256 | `--file` |
| `bump` | sobe versão, builda, testa, commita, taga e pusha | `build`/`minor`/`major`, `--dry-run`, `--no-push` |
| `devices` | descobre Rokus na rede (SSDP + fallback ECP) | — |
| `deploy` | build + sideload + launch | `--ip`, `--file`, `--no-build`, `--password`, `--no-launch`, `--logs [seg]`, `--quiet` |
| `watch` | redeploy automático ao salvar | `--ip`, `--password`, `--interval`, `--debounce`, `--no-logs` |
| `launch` | abre o canal de dev na TV | `--ip` |
| `logs` | console de debug (telnet 8085) | `--ip`, `--seconds` |

Variáveis de ambiente: `ROKU_IP` (IP da TV) e `ROKU_DEV_PASSWORD` (senha do modo
desenvolvedor) — evita repetir `--ip`/`--password`.

## Ciclo completo de release

```bash
make check                            # 1. valida e empacota (nao mexe na TV)
make deploy IP=192.168.2.103          # 2. testa na TV de verdade
make bump PART=build                  # 3. publica: 1.0.0 -> 1.0.1
```

O `bump` faz, em ordem, e aborta se qualquer passo falhar:

1. exige **working tree limpo** (nada de commitar alteração pela metade);
2. sobe o número no `manifest` (`build`, `minor` ou `major`, zerando os menores);
3. **builda e testa** o pacote com a versão nova — se falhar, **reverte o manifest**
   e não commita nada;
4. `git commit` + `git tag -a v<versao>`;
5. `git push` do branch e da tag → a CI builda e cria a Release.

Guardas: tag já existente (local ou remota) aborta; `--dry-run` mostra o plano;
`--no-push` commita e taga sem enviar.

```
$ make bump PART=minor
versao : 1.0.0 -> 1.1.0  (minor)
tag    : v1.1.0

  ok dist/hello-world-roku-1.1.0.zip  (1.1 KiB) sha256 a438603c94691458...
  ok commit + tag v1.1.0
  ok push main + v1.1.0
     release: https://github.com/alan-n7x/hello_roku/releases/tag/v1.1.0
     acompanhe a CI com: gh run watch
```

Regra prática: `build` para correção, `minor` para funcionalidade nova, `major`
quando quebra compatibilidade.

## Deploy ao salvar (`watch`)

Roku **nao tem live server**: SceneGraph so roda no aparelho, nao existe preview
no navegador nem emulador oficial. O mais proximo de um "hot reload" e este
laco: salva o arquivo → o CLI empacota, instala e reabre o canal na TV.

```bash
ROKU_DEV_PASSWORD='...' make watch IP=192.168.2.103
```

```
watch: enviando para 192.168.2.103 (Ctrl+C para parar)
  ok 22:10:01 hello-world-roku-1.0.0.zip -> Install Success
vigiando source/, components/ e manifest (a cada 1s)
  ~ alteracao detectada
  ok 22:10:07 hello-world-roku-1.0.0.zip -> Install Success
```

- vigia so o que entra no pacote (`source/`, `components/`, `manifest`);
- espera o editor terminar de salvar (`--debounce`, padrao 0.4s);
- abre o console 8085 junto (desligue com `--no-logs`);
- se a TV estiver offline ou a senha errada, **avisa e continua** vigiando.

Custo real: cada salvamento = um install (~2–4 s) e a TV reabre o canal (splash
aparece). Nao e instantaneo como web; para logica pura, prefira `make check`
antes de cada envio.

## Fazendo na mão (sem automação)

O CLI só automatiza o que dá para fazer à mão. O fluxo real é este:

**1. Zipar** — `manifest` na raiz do zip, nunca dentro de uma pasta:

```bash
cd /home/alan-santos/Projetos/hello_roku
zip -r dist/hello.zip manifest source components
unzip -l dist/hello.zip     # 'manifest' tem que aparecer sem pasta na frente
```

**2. Instalar** — abra `http://192.168.2.103/` no navegador, arraste o zip e
clique em **Install**. Ele pede a senha do modo desenvolvedor (usuário
`rokudev`, autenticação Digest).

**3. Abrir** — no portal, botão **Launch**, ou:

```bash
curl -d '' http://192.168.2.103:8060/launch/dev
```

**4. Ver os `print()`** — console de debug na 8085:

```bash
telnet 192.168.2.103 8085
```

No VS Code: `Ctrl+`` ` `` para o terminal integrado e rode os mesmos comandos.
Extensões úteis: *BrightScript Language* (F5 com breakpoint) e *Roku Developer*
(instalar/launch pelo painel). O `zip` manual não é reproduzível (timestamps) e
não valida nada antes de ir para a TV — é exatamente o que `make check` resolve.

## CI (GitHub Actions)

`.github/workflows/build.yml` roda em todo push/PR e é o mesmo pipeline local:

1. `validate` → `package` → `verify`;
2. confere que o build é **reproduzível** (empacota duas vezes e compara sha256);
3. publica o zip + `build.json` como **artifact** `canal-<sha>` (30 dias).

Em tag `v*` o job `release` cria uma **GitHub Release** com o zip anexado:

```bash
git tag v1.0.1 && git push origin v1.0.1
```

Ver daqui: `gh run list` e `gh run watch`. O artifact é o insumo do sideload
manual — baixe, arraste no portal da TV e pronto.

## Releases e download

**Sim**: cada tag `v*` gera uma GitHub Release **com o zip anexado para download**
— em https://github.com/alan-n7x/hello_roku/releases.

O que vem em cada release:

| Asset | Para que serve |
| --- | --- |
| `hello-world-roku-<versao>.zip` | pacote do canal, pronto para sideload |
| `build.json` | título, versão, sha256, tamanho e lista de arquivos |

Só existe release **quando você cria uma tag**. `git push` comum não publica nada
(além do artifact temporário da CI, que expira em 30 dias).

```bash
gh release list                              # o que já foi publicado
gh release download v1.0.1 -D ~/Downloads    # baixa o zip de uma versão
# ou pelo navegador: Releases -> v1.0.1 -> Assets
```

**Importante:** isso é um **pacote de desenvolvimento**, não um app de loja.
Quem for instalar precisa de uma TV em **modo desenvolvedor** e do portal
`http://<ip-da-tv>/` para arrastar o zip. Ele não aparece na Roku Channel Store
e não é assinado — assinatura só é exigida para publicar na loja.

## O que o build faz

1. **Lê o `manifest`** e deriva nome e versão do artefato (`title` +
   `major/minor/build_version`) — a versão nunca é digitada à mão.
2. **Seleciona arquivos por whitelist**: `manifest`, `source/`, `components/` e
   tudo que for citado como `pkg:/...` — inclusive no `manifest` (ícones e
   splash em `images/`). Pasta não referenciada (como `img/` hoje) fica fora do
   pacote e o CLI avisa por quê.
3. **Valida antes de empacotar** e aborta se algo quebraria na TV:
   - `manifest` com `title`/versões;
   - `source/main.brs` com `sub Main()`;
   - todo `pkg:/caminho` referenciado existe de fato no pacote.
4. **Gera um zip determinístico** (ordem e timestamps fixos): o mesmo código
   produz sempre o mesmo SHA-256, o que dá diff/checagem confiável em CI.
5. Escreve **`dist/build.json`** com título, versão, sha256, tamanho e lista de
   arquivos — metadados *ao lado* do zip, não dentro dele.

Exemplo de saída:

```
canal   : Hello World Roku  (v1.0.1)
arquivos: 10
  + components/MainScene.brs
  + components/MainScene.xml
  + images/channel-poster_fhd.png
  + images/channel-poster_hd.png
  + images/channel-poster_sd.png
  + images/splash-screen_fhd.jpg
  + images/splash-screen_hd.jpg
  + images/splash-screen_sd.jpg
  + manifest
  + source/main.brs
  - img/ (nao referenciado, fora do pacote)

  ok dist/hello-world-roku-1.0.1.zip  (136.8 KiB) sha256 5b6fda60211b5405...
```

## Padrão do pacote (comparado ao sample oficial)

O sample oficial `rokudev/hello-world` organiza o repo assim:

```
source/                 <- a RAIZ do app (é o que vira a raiz do zip)
  manifest
  components/helloworld.xml
  images/channel-poster_*.png, splash-screen_*.jpg
  source/Main.brs
makefile/               <- fora do pacote
dist/apps/hello-world.zip
```

O nosso é equivalente no que importa — **a raiz do zip é o app**:

| Entra no zip | Fica fora |
| --- | --- |
| `manifest`, `source/`, `components/`, `images/` | `tools/`, `Makefile`, `README.md`, `.github/`, `img/` |

Diferenças conscientes:

| Item | Sample oficial | Aqui | Motivo |
| --- | --- | --- | --- |
| layout | `source/` é a raiz do app | repo root é a raiz do app | o zip resultante é o mesmo; sem `source/source/` |
| build | `makefile/app.mk` | `tools/roku.py` | mesmo artefato, com validação e sha256 |
| instalar | `make install` (curl `/plugin_install`) | `make deploy` (mesmo endpoint + Digest) | idêntico ao oficial |
| versão | `manifest` **e** `VERSION` no makefile | só `manifest` | uma fonte da verdade |
| ícones/splash | `mm_icon_focus_*`, `splash_screen_*` | idem | padrão exigido pela loja |
| componente | script inline no XML (CDATA) | `.brs` separado | mais fácil de ler e depurar |
| zip | inclui entradas de diretório, PNG `stored` | só arquivos, PNG/JPG `stored` | diretório não é exigido |
| `ui_resolutions` | não usa | removido | obsoleto desde o OS 8 |

Imagens: `images/` é gerado por `python3 tools/make_assets.py` (placeholders nos
tamanhos oficiais). Substitua os arquivos por arte real mantendo os nomes.

## README dentro do pacote?

**Não.** Tecnicamente a Roku ignora arquivos extras: um `.md` na raiz do zip não
impede o install. Mas ele só engorda o pacote, vai junto para a TV e, se um dia
o canal for publicado, vai para a loja — markdown não serve para nada em runtime
(`pkg:/` só expõe os arquivos ao próprio app).

O padrão profissional é:

- `README.md` **na raiz do repositório** (para humanos, versionado);
- metadados de build em **`dist/build.json`**, ao lado do zip;
- o zip contém **apenas o que o canal executa**.

Se precisar mesmo levar um arquivo de texto para dentro do canal, inclua o
diretório explicitamente (`make package ARGS="--include docs"`) e ele vira
`pkg:/docs/...`, acessível via `ReadAsciiFile()` no BrightScript.

## Git e `dist/`

`dist/` é **artefato**, não código: está no `.gitignore`. O que se versiona é a
fonte; o zip sai do build (local ou CI) e, quando precisa ser distribuído, vai
anexado a uma **GitHub Release** — não commitado.

- Canal de **dev**: zip sem assinatura é aceito (é o que este projeto usa).
- Publicação na **loja**: exige pacote **assinado** por canal; a assinatura é
  gerada fora do repo, com a chave privada guardada em segredo de CI.

## Solução de problemas

| Sintoma | Causa / correção |
| --- | --- |
| `HTTP 401` | senha errada (o usuário é sempre `rokudev`) |
| `404 em /plugin_install` | *Enable installer* desligado nas configurações de dev |
| `Install Failure: invalid package` | `manifest` não está na raiz do zip (zipou a pasta) |
| `Identical to previous version` | o zip é igual ao que já está na TV — não é erro |
| `:8085 indisponível` | console de debug desligado, ou canal não está rodando |
| `bump: alteracoes nao commitadas` | commite (ou `git stash`) antes de lançar versão |
| `a tag vX ja existe` | essa versão já foi publicada; suba outro número |
| `deploy` falha mas o `watch` continua | comportamento esperado: o watcher não morre por erro |

`make check` é o primeiro comando a rodar quando algo parece estranho: ele valida
o projeto sem tocar na TV.

## Glossário rápido

| Termo | Significado |
| --- | --- |
| **manifest** | arquivo de metadados do canal (título, versão, resolução) |
| **pkg:** | caminho virtual dos arquivos dentro do pacote (`pkg:/components/...`) |
| **SceneGraph** | modelo de UI do Roku (components `.xml` + scripts `.brs`) |
| **sideload** | instalar um zip de dev na TV pelo portal — não é publicar na loja |
| **ECP (8060)** | API HTTP para `launch`, `query/apps`, `active-app` |
| **debug console (8085)** | telnet onde aparecem os `print()` do BrightScript |
| **sha256** | impressão digital do pacote; muda se o conteúdo mudar |
| **build reproduzível** | mesma entrada → mesmo zip byte a byte (timestamps fixos) |
| **artifact** | arquivo temporário que a CI guarda (30 dias) |
| **release** | página versionada do GitHub com os assets para download |

## Notas

- `ui_resolutions` foi removido do `manifest`: é obsoleto desde o Roku OS 8 e o
  sample oficial da Roku não usa (o framework já escala para 1080p).
- O manifest declara `mm_icon_focus_*` (ícone na grade inicial) e
  `splash_screen_*` (tela de abertura); por isso o build inclui `images/`.
- Console de debug usa a porta **8085** (telnet); ECP usa **8060**.
- Canal de desenvolvimento aparece no app como **"Hello World Roku"**, id `dev`.
- Alternativas do ecossistema: extensão *BrightScript Language* (VS Code, build +
  debug com breakpoint), `brighterscript` e `roku-deploy`. Este CLI é
  intencionalmente sem dependências e serve de base para CI.

## Próximos passos

- [x] Workflow de CI que roda `make check` e publica zip/build.json como artifact
      e GitHub Release.
- [ ] Testes: `bsc`/`rooibos` para lógica em BrightScript.
- [x] Versão automática (`make bump PART=minor`) a partir do `manifest`.

## Licença

MIT — veja [LICENSE](LICENSE). Você pode usar, copiar, modificar e distribuir,
mantendo o aviso de copyright. As imagens em `images/` são placeholders gerados
por `tools/make_assets.py` e seguem a mesma licença.
