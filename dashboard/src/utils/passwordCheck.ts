const VIETNAMESE_DIACRITIC_RE =
  /[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]/i;

export interface PasswordInspection {
  hasVietnameseDiacritics: boolean;
  hasOuterWhitespace: boolean;
}

export function inspectPasswordInput(value: string): PasswordInspection {
  return {
    hasVietnameseDiacritics: VIETNAMESE_DIACRITIC_RE.test(value),
    hasOuterWhitespace: value.length > 0 && value !== value.trim(),
  };
}

export function validateNewPasswordSafety(password: string): string | null {
  if (password.length < 8) {
    return 'Mật khẩu phải có ít nhất 8 ký tự (khuyến nghị >= 12 ký tự).';
  }
  const check = inspectPasswordInput(password);
  if (check.hasOuterWhitespace) {
    return 'Mật khẩu đang có dấu cách thừa ở đầu hoặc cuối. Hãy xóa khoảng trắng thừa để tránh lỗi khi đăng nhập lại.';
  }
  if (check.hasVietnameseDiacritics) {
    return 'Phát hiện chữ Tiếng Việt có dấu trong mật khẩu (do đang bật Unikey/Telex). Hãy tắt bộ gõ Tiếng Việt rồi nhập lại.';
  }
  return null;
}
