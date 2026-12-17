async function prepareFoodPhoto(file) {
  if (!file.size || file.size > 16 * 1024 * 1024 || !file.type.startsWith("image/")) throw new Error();
  const bitmap = await createImageBitmap(file);
  const canvas = document.createElement("canvas");
  try {
    const scale = Math.min(1, 1536 / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.85));
    if (!blob || blob.type !== "image/jpeg" || !blob.size || blob.size > 3 * 1024 * 1024) throw new Error();
    return await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = reader.onabort = reject;
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.readAsDataURL(blob);
    });
  } finally {
    bitmap.close();
    canvas.width = canvas.height = 0;
  }
}
