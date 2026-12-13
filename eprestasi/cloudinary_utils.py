import logging

import cloudinary.uploader

logger = logging.getLogger(__name__)


def hapus_file_cloudinary(file_field):

    if not file_field:
        return False

    public_id = getattr(file_field, 'public_id', None)
    if not public_id:
        return False

    for resource_type in ('image', 'raw', 'video'):
        try:
            hasil = cloudinary.uploader.destroy(
                public_id, resource_type=resource_type, invalidate=True
            )
            if hasil.get('result') == 'ok':
                return True
        except Exception:
            logger.exception(
                'Gagal menghapus file Cloudinary public_id=%s (resource_type=%s)',
                public_id, resource_type,
            )
            continue

    return False


def hapus_sertifikat_prestasi(prestasi):

    sertifikat_qs = prestasi.sertifikat_set.all()
    for sertifikat in sertifikat_qs:
        hapus_file_cloudinary(sertifikat.file)
    sertifikat_qs.delete()


def hapus_dokumentasi_prestasi(prestasi):

    dokumentasi_qs = prestasi.dokumentasi_set.all()
    for dokumentasi in dokumentasi_qs:
        hapus_file_cloudinary(dokumentasi.foto)
    dokumentasi_qs.delete()


def hapus_dokumen_puspresnas(prestasi, simpan_perubahan=True):

    if not prestasi.dokumen_puspresnas:
        return
    hapus_file_cloudinary(prestasi.dokumen_puspresnas)
    prestasi.dokumen_puspresnas = None
    prestasi.jenis_wilayah_puspresnas = None
    prestasi.jenis_penyelenggara_puspresnas = None
    if simpan_perubahan:
        prestasi.save(update_fields=[
            'dokumen_puspresnas', 'jenis_wilayah_puspresnas', 'jenis_penyelenggara_puspresnas',
        ])


def hapus_semua_file_prestasi(prestasi, simpan_perubahan=True):

    hapus_sertifikat_prestasi(prestasi)
    hapus_dokumentasi_prestasi(prestasi)
    hapus_dokumen_puspresnas(prestasi, simpan_perubahan=simpan_perubahan)
