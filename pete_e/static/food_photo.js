// Bound the *encoded* request too. 160 KiB of JPEG takes about 214 KiB
// in JSON, below the larger synthetic check. Resize only when necessary.
async function prepareFoodPhoto(file) {
  if (!file.size || file.size > 16 * 1024 * 1024 || !file.type.startsWith("image/")) throw new Error();
  const bitmap = await createImageBitmap(file);
  const canvas = document.createElement("canvas");
  try {
    for (const [edge, quality] of [[1536, .85], [1280, .76], [1024, .7], [800, .65], [600, .6], [480, .55]]) {
      const scale = Math.min(1, edge / Math.max(bitmap.width, bitmap.height));
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", quality));
      if (!blob || blob.type !== "image/jpeg" || !blob.size) throw new Error();
      if (blob.size > 160 * 1024) continue;
      return await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = reader.onabort = reject;
        reader.onload = () => resolve(reader.result.split(",")[1]);
        reader.readAsDataURL(blob);
      });
    }
    throw new Error("Photo exceeds upload limit");
  } finally {
    bitmap.close();
    canvas.width = canvas.height = 0;
  }
}
