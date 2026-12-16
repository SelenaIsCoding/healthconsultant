// Match the multipart metadata to the bytes before sending the original file.
export async function prepareAttachment(file) {
  const bytes = new Uint8Array(await file.slice(0, 16).arrayBuffer());
  const header = String.fromCharCode(...bytes);
  const png = header.startsWith("\x89PNG\r\n\x1a\n");
  const jpeg = header.startsWith("\xff\xd8\xff");
  if (png || jpeg) {
    const type = png ? "image/png" : "image/jpeg";
    const validName = png ? /\.png$/i : /\.jpe?g$/i;
    if (file.type === type && validName.test(file.name)) return file;
    const name = validName.test(file.name) ? file.name :
      file.name.replace(/\.[^.]*$/, "") + (png ? ".png" : ".jpg");
    return new File([file], name, { type, lastModified: file.lastModified });
  }
  const webp = header.startsWith("RIFF") && header.slice(8, 12) === "WEBP";
  const heif = header.slice(4, 8) === "ftyp" && /^(heic|heix|mif1|avif)$/.test(header.slice(8, 12));
  if (!webp && !heif) {
    throw new Error("无法识别文件内容。请重新导出为 PNG、JPEG 或 PDF，直接修改扩展名无效。");
  }
  const image = await createImageBitmap(file).catch(() => null);
  if (!image) throw new Error("浏览器无法读取该图片，请用预览打开并导出为 JPEG 或 PNG。");
  try {
    const canvas = document.createElement("canvas");
    canvas.width = image.width;
    canvas.height = image.height;
    canvas.getContext("2d").drawImage(image, 0, 0);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
    if (!blob || blob.size > 10 * 1024 * 1024) {
      throw new Error("图片转为 PNG 后无法上传，请导出为 10MB 以内的 JPEG。");
    }
    return new File([blob], file.name.replace(/\.[^.]*$/, "") + ".png", { type: "image/png" });
  } finally {
    image.close();
  }
}
