import json

def get_watchmen_compute_func(client_factory, model_name="gpt-5-mini", max_tokens=4000):
    def watchmen_task(lector_data, extract_data, watchmen_prompt_data):
        """
        lector_data: output from get_lector_compute_func
        extract_data: output from extract_page
        watchmen_prompt_data: {"system_prompt": "..."}
        """
        findings = lector_data.get("findings", [])
        if not findings:
            return {"findings": []}
            
        system_prompt = watchmen_prompt_data["system_prompt"]
        p_num = extract_data["page_num"]
        
        boxes = extract_data["boxes"]
        boxes_text = "\n\n".join([f"Box {box['box_id']}: {box['text']}" for box in boxes])
        
        w_list = []
        for idx, f in enumerate(findings):
            w_list.append({
                "page": p_num,
                "finding_id": idx,
                "issue": f.get("issue")
            })
            
        user_content = [
            {"type": "text", "text": f"This is page {p_num}.\nExtracted Text Boxes:\n{boxes_text}"},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{extract_data['image_b64']}", "detail": "high"}},
            {"type": "text", "text": json.dumps(w_list)}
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
            data = {"findings": []}
            
        # Merge pedantic flags back
        watchmen_reports = data.get("findings", [])
        report_map = {rep.get("finding_id"): rep.get("is_pedantic", False) for rep in watchmen_reports if "finding_id" in rep}
        
        merged_findings = []
        for idx, f in enumerate(findings):
            new_f = dict(f)
            new_f["is_pedantic"] = report_map.get(idx, False)
            merged_findings.append(new_f)
            
        return {
            "findings": merged_findings,
            "lector_type": lector_data.get("lector_type"),
            "usage": {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "model": model_name
            }
        }
        
    return watchmen_task
