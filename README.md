# Завдання на 60 балів з дисципліни «Безпека програм та даних»

**Виконав:** Зінченко Г. Є., ПЗПІ-23-9.

## Виконані завдання

1. Розшифрування повідомлення методом частотного аналізу.
2. Підписання документів за допомогою КЕП у форматах PAdES та CAdES.
3. Розробка сторінки донатів з інтеграцією LiqPay у тестовому режимі.

## Запуск сторінки донатів

Потрібні Python 3.13 і Node.js 24. У PowerShell виконайте команди з кореня репозиторію.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }
```

Додайте тестові ключі LiqPay у файл `backend/.env`. Запустіть сервер у цьому вікні PowerShell.

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

В іншому вікні PowerShell виконайте команди з кореня репозиторію.

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

Відкрийте [сторінку донатів](http://127.0.0.1:5173).

## Матеріали для захисту

- [Документи, підписані КЕП у форматі PAdES](https://drive.google.com/drive/u/1/folders/1FtC7b-LA3QAyFkiAT7n7_sWEPrtUmbOX)
- [Документи, підписані КЕП у форматі CAdES (detached)](https://drive.google.com/drive/u/1/folders/1aIuIRIOnPISSGJ7-FY5HV_wy7TbLGszu)
- [Відеодемонстрація ходу виконання та результатів роботи](https://youtu.be/3FY-geA6VOA)

Посилання на відео ідентифікації особи наведено у додатку А звіту
