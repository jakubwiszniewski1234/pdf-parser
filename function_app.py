import json
import logging
from dataclasses import asdict
import azure.functions as func
from parser import parse_math_script_from_bytes

app = func.FunctionApp()


@app.blob_trigger(
    arg_name="inputblob",
    path="raw-pdfs/{name}",
    connection="AzureWebJobsStorage",
    source="EventGrid",
)
@app.blob_output(
    arg_name="outputblob",
    path="processed-chunks/{name}.jsonl",
    connection="AzureWebJobsStorage",
)
def process_math_pdf(inputblob: func.InputStream, outputblob: func.Out[str]) -> None:
    if not inputblob.name.lower().endswith(".pdf"):
        logging.info(f"Pominięto plik niebędący PDF-em: {inputblob.name}")
        return

    logging.info(f"Przetwarzanie pliku: {inputblob.name} ({inputblob.length} B)")
    pdf_bytes = inputblob.read()
    chunks = parse_math_script_from_bytes(pdf_bytes)

    jsonl_payload = "\n".join(
        json.dumps(asdict(chunk), ensure_ascii=False) for chunk in chunks
    )
    outputblob.set(jsonl_payload)
    logging.info(f"Zapisano {len(chunks)} bloków do kontenera processed-chunks.")