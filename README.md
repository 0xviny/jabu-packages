# Pacotes da Jabu

Este repositório é a lista de pacotes que dá para instalar com `jabu install`.
Cada pacote é uma pasta em `packages/` com um `manifest.json` dizendo onde está o código.

```
jabu install discord          # instala e salva no jabu.json
jabu install discord@0.1.0    # uma versão específica
jabu install                  # instala tudo que está no jabu.json
jabu remove discord           # remove
```

O código fica em `jabu_modules/`, e é só usar com `import discord`.

## Publicar um pacote

### 1. Prepare o repositório do pacote

No repositório do seu pacote (no GitHub, público), rode:

```
jabu init
```

Isso cria um `jabu.json`. Deixe ele assim:

```json
{
  "name": "meu_pacote",
  "version": "0.1.0",
  "main": "meu_pacote.jabu",
  "dependencies": {}
}
```

- `name`: de 2 a 32 caracteres, só `a-z`, `0-9` e `_`, começando com letra. É o nome usado no `import`.
- `main`: o arquivo que o `import meu_pacote` abre.
- Só o que tem `pub` pode ser usado por quem instala: `pub fn`, `pub struct`.
- Se quiser, coloque testes em `tests/`: cada `teste.jabu` com um `teste.out` com a saída esperada. Eles rodam antes de publicar.
- Se quiser uma foto no marketplace, coloque `"icon": "icon.png"` (uma imagem do repositório, até 1 MB, `.png`, `.jpg`, `.gif`, `.webp` ou `.svg`) ou um endereço `https://`. Quadrada fica melhor. Sem `icon`, o pacote aparece sem foto.
- Se o pacote serve de ponto de partida pra projetos, coloque `"templates": { "bot": "./templates/bot/" }`. Aí qualquer um começa um projeto com `jabu init meu_pacote:bot`.

Confira se não tem erro:

```
jabu check meu_pacote.jabu
```

Faça o commit e o push. Copie o hash completo do commit (40 caracteres):

```
git rev-parse HEAD
```

### 2. Abra um pull request aqui

1. Faça um fork deste repositório.
2. Crie `packages/meu_pacote/manifest.json` a partir do [`template.json`](template.json):

```json
{
  "name": "meu_pacote",
  "description": "O que o pacote faz, em uma frase",
  "authors": [
    { "name": "Seu Nome", "github": "seu-usuario" }
  ],
  "license": "MIT",
  "repository": "https://github.com/seu-usuario/meu-pacote",
  "keywords": ["exemplo"],
  "versions": [
    { "version": "0.1.0", "commit": "hash de 40 caracteres" }
  ]
}
```

3. Abra o pull request.

### 3. A checagem

Um workflow confere o pull request antes de qualquer pessoa olhar. Ele:

- confere os campos do `manifest.json` e se o nome da pasta é o nome do pacote;
- confere se você está em `authors` (pacote novo) ou já era autor (atualização);
- confere se nenhuma versão publicada foi mudada ou apagada;
- baixa o código daquele commit e confere o tamanho (até 5 MB);
- confere se o `jabu.json` tem o mesmo nome e a mesma versão;
- confere se o `icon` e as pastas de `templates` existem no repositório;
- instala as dependências, roda `jabu check` e os testes em `tests/`.

Se algo der errado, o pull request fica com um ✗ e a lista do que corrigir aparece em **Details**.
Com tudo certo, a equipe faz o merge e o pacote já pode ser instalado.

## Publicar uma versão nova

No mesmo `manifest.json`, adicione a versão nova **no fim** da lista:

```json
"versions": [
  { "version": "0.1.0", "commit": "..." },
  { "version": "0.2.0", "commit": "..." }
]
```

Não mude nem apague versões antigas: quem já usa continua instalando exatamente o mesmo código.
Por isso cada versão aponta para um commit, e não para uma tag, que pode ser movida.

## Regras

- Um pacote precisa fazer algo útil. Pacotes vazios, de teste ou que só reservam um nome são removidos.
- Nada de código malicioso, que colete dados sem avisar ou que baixe coisas escondido.
- Nomes iguais ou parecidos demais com pacotes que já existem podem ser recusados.
- A equipe pode remover um pacote que quebre essas regras.

Dúvidas: [Discord da Jabu](https://discord.gg/EQHv5rhUmX).
