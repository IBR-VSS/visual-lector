import json

def get_lector_compute_func(lector_type, client_factory, model_name="gpt-5-mini", max_tokens=4000):
    def lector_task(node, extract_data, prompt_data):
        """
        extract_data: output from extract_page
        prompt_data: {"system_prompt": "...", "output_format_prompt": "..."}
        """
        system_prompt = prompt_data["system_prompt"] + "\n\n" + prompt_data["output_format_prompt"]

        boxes = extract_data["boxes"]
        boxes_text = "\n\n".join([f"Box {box['box_id']}: {box['text']}" for box in boxes])
        p_num = extract_data["page_num"]

        user_content = [
            {"type": "text", "text": f"This is page {p_num}.\nExtracted Text Boxes:\n{boxes_text}"},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{extract_data['image_b64']}", "detail": "high"}}
        ]

        client = client_factory()
        response = client.chat.completions.create(
            model=model_name,
            response_format={"type": "json_object"},
            reasoning_effort="medium",
            max_completion_tokens=max_tokens,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content}
            ]
        )
        content = response.choices[0].message.content
        usage = response.usage
        
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            logging.error("JSON Decode Failure")
            data = {"findings": []} # Fallback

        findings = data.get("findings", [])
        
        # Ensure finding structure
        validated_findings = []
        for f in findings:
            new_f = dict(f)
            new_f["page"] = f.get("page", p_num)
            new_f["type"] = lector_type
            validated_findings.append(new_f)
            
        return {
            "findings": validated_findings,
            "lector_type": lector_type,
            "usage": {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "model": model_name
            }
        }

    return lector_task
