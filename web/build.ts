// Ship the board inside the wheel. No browser dependencies at runtime.
process.chdir(import.meta.dir);
const result = await Bun.build({ entrypoints: ["./main.ts"], minify: true });
if (!result.success) throw new AggregateError(result.logs);
const script = (await result.outputs[0].text()).replaceAll(
  "</script",
  "<\\/script",
);
const html = (await Bun.file("index.html").text())
  .replace(
    '<link rel="stylesheet" href="./board.css">',
    "<style>" + (await Bun.file("board.css").text()) + "</style>",
  )
  .replace(
    '<script type="module" src="./main.ts"></script>',
    () => '<script type="module">' + script + "</script>",
  );
await Bun.write("../tossup/board.html", html);
