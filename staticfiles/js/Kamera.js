async function kompres(file, maks = 2000) {
  const img = await createImageBitmap(file, { imageOrientation: 'from-image' });
  const skala = Math.min(1, maks / Math.max(img.width, img.height));
  const canvas = document.createElement('canvas');
  canvas.width = img.width * skala;
  canvas.height = img.height * skala;
  canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise(r => canvas.toBlob(r, 'image/jpeg', 0.85));
  return new File([blob], `foto-${Date.now()}.jpg`, { type: 'image/jpeg' });
}

console.log('kamera.js aktif');
document.querySelectorAll('input[name="file_sertifikat"], input[name="foto_dokumentasi"]').forEach(input => {
  const tombol = document.createElement('button');
  tombol.type = 'button';
  tombol.className = 'btn btn-outline-secondary mt-2';
  tombol.textContent = 'Foto pakai kamera';
  input.after(tombol);

  tombol.onclick = () => {
    const kamera = document.createElement('input');
    kamera.type = 'file';
    kamera.accept = 'image/*';
    kamera.capture = 'environment';
    kamera.onchange = async () => {
      if (!kamera.files[0]) return;
      const dt = new DataTransfer();
      dt.items.add(await kompres(kamera.files[0]));
      input.files = dt.files;   // masuk ke field Django asli
      input.dispatchEvent(new Event('change', { bubbles: true }));
    };
    kamera.click();
  };
});