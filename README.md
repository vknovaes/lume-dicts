# Lume Dictionary Packs (`lume-dicts`)

Pacotes de dicionários offline (sinônimos, antônimos e definições) no formato binário imutável **`.ldic`** (`memmap2`, busca $O(\log N)$ sob demanda) para o editor **Lume**.

## Idiomas disponíveis (`v1`)

| Código | Idioma | Fonte | Licença |
| :--- | :--- | :--- | :--- |
| `pt-br` | Português (Brasil) | OpenWordnet-PT v1.1.0 + Lume Editorial | CC-BY 4.0 |
| `en-us` | English (US) | Open English WordNet 2026 | CC-BY 4.0 |
| `en-uk` | English (UK) | Open English WordNet 2026 (UK) | CC-BY 4.0 |
| `es` | Español | OMW / MCR Spanish WordNet 2.0 | CC-BY 3.0 |
| `fr` | Français | WOLF / OMW French WordNet 2.0 | CeCILL-C |
| `it` | Italiano | MultiWordNet / OMW Italian WordNet 2.0 | CC-BY 3.0 |
| `de` | Deutsch | OdeNet German WordNet 1.4 | CC-BY-SA 4.0 |

## Como usar

Dentro do **Lume**, abra **`Configurações (Ctrl+,) → Dicionários`** e clique em **Buscar catálogo** / **Baixar** no idioma desejado. O download é 100% sob demanda, o `manifest.json` é validado criptograficamente via **Ed25519** (chave pública embutida no Lume) e cada pacote `.ldic.gz` / `.ldic` é verificado por **SHA-256** antes de ser gravado atomicamente e mapeado via `mmap`.

## Reproduzir e assinar os pacotes localmente

```bash
python3 scripts/build_dicts.py
bash scripts/sign_manifest.sh
```

Consulte [ATTRIBUTIONS.md](./ATTRIBUTIONS.md) para os créditos e licenças completas das fontes léxicas.
