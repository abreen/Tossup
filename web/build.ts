// Ship the board inside the wheel. No browser dependencies at runtime.
process.chdir(import.meta.dir);

export async function page() {
  const result = await Bun.build({ entrypoints: ["./main.ts"], minify: true });
  if (!result.success) throw new AggregateError(result.logs);
  const script = (await result.outputs[0].text()).replaceAll(
    "</script",
    "<\\/script",
  );
  let css = await Bun.file("board.css").text();
  for (const [url, path] of css.matchAll(/url\((\.\/fonts\/[^)]+)\)/g)) {
    const font = Buffer.from(await Bun.file(path).arrayBuffer()).toString("base64");
    css = css.replace(url, "url(data:font/woff2;base64," + font + ")");
  }
  return (await Bun.file("index.html").text())
    .replace(
      '<link rel="stylesheet" href="./board.css">',
      () => "<style>" + css + "</style>",
    )
    .replace(
      '<script type="module" src="./main.ts"></script>',
      () => '<script type="module">' + script + "</script>",
    );
}

if (import.meta.main) await Bun.write("../tossup/board.html", await page());
